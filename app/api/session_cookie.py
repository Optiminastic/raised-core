from starlette.responses import Response

from app.core.config import Settings
from app.core.constants import (
    OIDC_TX_COOKIE_NAME,
    OIDC_TX_TTL,
    SESSION_COOKIE_NAME,
    SESSION_COOKIE_PATH,
    SESSION_COOKIE_SAMESITE,
    SESSION_TTL,
)


def set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=int(SESSION_TTL.total_seconds()),
        path=SESSION_COOKIE_PATH,
        secure=settings.cookie_secure,
        httponly=True,
        samesite=SESSION_COOKIE_SAMESITE,
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path=SESSION_COOKIE_PATH,
        secure=settings.cookie_secure,
        httponly=True,
        samesite=SESSION_COOKIE_SAMESITE,
    )


def set_oidc_tx_cookie(response: Response, value: str, settings: Settings) -> None:
    """Carry state, nonce and the PKCE verifier from /auth/login to /auth/callback.

    SameSite stays "lax", never "strict". The callback is a cross-site top-level
    GET - Optiminastic ID redirects the browser back here - and under "strict"
    the browser withholds this cookie, so every sign-in would fail with a state
    mismatch that looks like an attack rather than a config error.
    """
    response.set_cookie(
        key=OIDC_TX_COOKIE_NAME,
        value=value,
        max_age=int(OIDC_TX_TTL.total_seconds()),
        path=SESSION_COOKIE_PATH,
        secure=settings.cookie_secure,
        httponly=True,
        samesite=SESSION_COOKIE_SAMESITE,
    )


def clear_oidc_tx_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=OIDC_TX_COOKIE_NAME,
        path=SESSION_COOKIE_PATH,
        secure=settings.cookie_secure,
        httponly=True,
        samesite=SESSION_COOKIE_SAMESITE,
    )
