import base64
import binascii
import json
import secrets
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import RedirectResponse

from app.api.dependencies import (
    AppSettings,
    CurrentUser,
    get_auth_rate_limiter,
    get_auth_service,
)
from app.api.dependencies import Oidc
from app.api.session_cookie import (
    clear_oidc_tx_cookie,
    clear_session_cookie,
    set_oidc_tx_cookie,
    set_session_cookie,
)
from app.core.config import AuthMode
from app.core.constants import OIDC_TX_COOKIE_NAME
from app.core.errors import AppError, BadRequestError, ForbiddenError
from app.core.clock import utc_now
from app.core.errors import RateLimitedError
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.security import create_session_token
from app.models import User
from app.schemas.auth import GoogleSignInIn
from app.schemas.user import UserOut
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])

UNKNOWN_CLIENT_KEY = "unknown"


@router.post("/google", response_model=UserOut)
def sign_in_with_google(
    payload: GoogleSignInIn,
    request: Request,
    response: Response,
    settings: AppSettings,
    service: Annotated[AuthService, Depends(get_auth_service)],
    limiter: Annotated[SlidingWindowRateLimiter, Depends(get_auth_rate_limiter)],
) -> User:
    if not settings.auth_mode.allows_legacy_google:
        raise ForbiddenError("Google sign-in has been retired. Use Optiminastic ID.")

    client_key = request.client.host if request.client else UNKNOWN_CLIENT_KEY
    if not limiter.allow(client_key):
        raise RateLimitedError()

    user = service.sign_in_with_google(payload.credential)
    token = create_session_token(user.id, settings.session_secret.get_secret_value(), utc_now())
    set_session_cookie(response, token, settings)
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def sign_out(settings: AppSettings) -> Response:
    # Clears Raise's own session only. The Optiminastic ID SSO session survives,
    # so signing back in is a silent redirect - which is the point of SSO, but it
    # does mean "sign out" on a shared machine does not end the SSO session.
    # RP-initiated logout (end_session_endpoint + id_token_hint) is the fix if
    # that becomes a real concern; it is deliberately not built yet.
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookie(response, settings)
    return response


@router.get("/me", response_model=UserOut)
def read_current_user(user: CurrentUser) -> User:
    return user


DEFAULT_NEXT_PATH = "/"


def _safe_next(raw: str | None) -> str:
    """Only same-site relative paths.

    The callback is a fresh open-redirect surface: an attacker who can choose
    where sign-in lands can bounce a freshly authenticated user off-site. A
    scheme, a host, or a protocol-relative "//evil.com" is discarded rather than
    rejected, so a malformed link still signs the user in - just to the default
    page.
    """
    if not raw or not raw.startswith("/") or raw.startswith("//"):
        return DEFAULT_NEXT_PATH
    parts = urlsplit(raw)
    if parts.scheme or parts.netloc:
        return DEFAULT_NEXT_PATH
    return raw


def _pack_tx(state: str, nonce: str, verifier: str, next_path: str) -> str:
    raw = json.dumps({"s": state, "n": nonce, "v": verifier, "p": next_path}).encode()
    return base64.urlsafe_b64encode(raw).decode()


def _unpack_tx(value: str | None) -> dict[str, str]:
    if not value:
        raise BadRequestError("Sign-in did not complete. Start again.")
    try:
        padded = value + "=" * (-len(value) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded))
    except (ValueError, binascii.Error) as exc:
        raise BadRequestError("Sign-in did not complete. Start again.") from exc
    if not all(key in data for key in ("s", "n", "v", "p")):
        raise BadRequestError("Sign-in did not complete. Start again.")
    return data


def _require_oidc_enabled(settings: AppSettings) -> None:
    if not settings.auth_mode.allows_oidc:
        raise ForbiddenError("Sign-in through Optiminastic ID is not enabled.")


@router.get("/login")
def begin_sign_in(
    request: Request,
    settings: AppSettings,
    oidc: Oidc,
    next: str | None = None,
) -> RedirectResponse:
    """Send the browser to Optiminastic ID. A GET, so the CSRF client-header
    middleware waves it through - it carries no credentials and changes nothing."""
    _require_oidc_enabled(settings)
    auth_request = oidc.authorization_request(redirect_uri=str(settings.oidc_redirect_uri))
    response = RedirectResponse(auth_request.url, status_code=status.HTTP_302_FOUND)
    set_oidc_tx_cookie(
        response,
        _pack_tx(
            auth_request.state, auth_request.nonce, auth_request.code_verifier, _safe_next(next)
        ),
        settings,
    )
    return response


def _failed_sign_in(settings: AppSettings, code: str) -> RedirectResponse:
    """Send the browser back to the login page with a reason.

    The callback is reached by a redirect, not by fetch(), so raising here would
    render a JSON error document in the address bar. The security property is
    that no session cookie is set - not the status code.
    """
    destination = f"{settings.frontend_origin.rstrip('/')}/login?error={code}"
    response = RedirectResponse(destination, status_code=status.HTTP_302_FOUND)
    clear_oidc_tx_cookie(response, settings)
    return response


@router.get("/callback")
def complete_sign_in(
    request: Request,
    settings: AppSettings,
    oidc: Oidc,
    service: Annotated[AuthService, Depends(get_auth_service)],
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    _require_oidc_enabled(settings)

    # Optiminastic ID can report its own failure (access_denied, and so on).
    if error or not code or not state:
        return _failed_sign_in(settings, error or "sign_in_incomplete")

    try:
        tx = _unpack_tx(request.cookies.get(OIDC_TX_COOKIE_NAME))
    except AppError:
        return _failed_sign_in(settings, "sign_in_incomplete")

    # Constant-time: state is the CSRF guard for the whole flow.
    if not secrets.compare_digest(state, tx["s"]):
        return _failed_sign_in(settings, "sign_in_incomplete")

    try:
        claims = oidc.exchange_code(
            code=code,
            code_verifier=tx["v"],
            nonce=tx["n"],
            redirect_uri=str(settings.oidc_redirect_uri),
        )
        user = service.sign_in_with_identity(claims)
    except AppError as exc:
        # Domain rejected, deactivated, bad token - all reasons a person needs
        # to see on the login page rather than as a JSON body.
        return _failed_sign_in(settings, exc.code)

    token = create_session_token(user.id, settings.session_secret.get_secret_value(), utc_now())
    destination = f"{settings.frontend_origin.rstrip('/')}{_safe_next(tx['p'])}"
    response = RedirectResponse(destination, status_code=status.HTTP_302_FOUND)
    set_session_cookie(response, token, settings)
    clear_oidc_tx_cookie(response, settings)
    return response
