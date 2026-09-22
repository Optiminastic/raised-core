"""OIDC client for Optiminastic ID (Keycloak).

Takes over the role `google_auth` plays today, with the same shape so the wiring
in `dependencies.py` barely moves. The difference is the direction of trust:
Google Identity Services handed the browser an ID token that this backend
verified, whereas here the backend performs an authorization-code exchange
server-side and no token ever reaches the browser.

Discovery metadata is fetched once and cached: endpoints are configuration, not
per-request data, and the issuer must never be guessed from a hardcoded path.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import urllib.parse
from dataclasses import dataclass
from typing import Any, Protocol

import jwt
import requests
from jwt import PyJWKClient

from app.core.errors import GoogleUnavailableError, InvalidGoogleTokenError
from app.domain.users import IdentityClaims, normalize_email

DISCOVERY_PATH = "/.well-known/openid-configuration"
DISCOVERY_TIMEOUT_SECONDS = 10
TOKEN_TIMEOUT_SECONDS = 15
# Keycloak signs with RS256. Pinning the algorithm list is what stops an
# alg-substitution attack ("none", or an HMAC forged with the public key).
ALLOWED_ALGORITHMS = ("RS256",)
REQUIRED_CLAIMS = ("exp", "iat", "iss", "aud", "sub")
PKCE_VERIFIER_BYTES = 64


@dataclass(frozen=True)
class AuthorizationRequest:
    """What the caller must keep until the callback comes back."""

    url: str
    state: str
    nonce: str
    code_verifier: str


class OidcClient(Protocol):
    def authorization_request(self, *, redirect_uri: str) -> AuthorizationRequest: ...

    def exchange_code(
        self, *, code: str, code_verifier: str, nonce: str, redirect_uri: str
    ) -> IdentityClaims: ...



def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


class KeycloakOidcClient:
    """Authorization-code + PKCE client. One instance per process."""

    def __init__(self, *, issuer: str, client_id: str, client_secret: str) -> None:
        self._issuer = issuer.rstrip("/")
        self._client_id = client_id
        self._client_secret = client_secret
        self._metadata: dict[str, Any] | None = None
        self._jwks: PyJWKClient | None = None

    # --- discovery ------------------------------------------------------------
    def _meta(self) -> dict[str, Any]:
        if self._metadata is None:
            try:
                response = requests.get(
                    f"{self._issuer}{DISCOVERY_PATH}", timeout=DISCOVERY_TIMEOUT_SECONDS
                )
                response.raise_for_status()
            except requests.RequestException as exc:
                raise GoogleUnavailableError() from exc
            metadata = response.json()
            # The issuer in the document must match what we asked for, or every
            # token we later verify would be checked against the wrong authority.
            if metadata.get("issuer", "").rstrip("/") != self._issuer:
                raise InvalidGoogleTokenError()
            self._metadata = metadata
        return self._metadata

    def _jwk_client(self) -> PyJWKClient:
        if self._jwks is None:
            self._jwks = PyJWKClient(self._meta()["jwks_uri"], cache_keys=True)
        return self._jwks

    # --- step 1: send the browser to Optiminastic ID ---------------------------
    def authorization_request(self, *, redirect_uri: str) -> AuthorizationRequest:
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier = _b64url(secrets.token_bytes(PKCE_VERIFIER_BYTES))
        challenge = _b64url(hashlib.sha256(verifier.encode()).digest())

        query = urllib.parse.urlencode(
            {
                "client_id": self._client_id,
                "response_type": "code",
                "scope": "openid profile email",
                "redirect_uri": redirect_uri,
                "state": state,
                "nonce": nonce,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                # Skip the realm's own login form and go straight to Google.
                "kc_idp_hint": "google",
            }
        )
        return AuthorizationRequest(
            url=f"{self._meta()['authorization_endpoint']}?{query}",
            state=state,
            nonce=nonce,
            code_verifier=verifier,
        )

    # --- step 2: swap the code for tokens, server to server --------------------
    def exchange_code(
        self, *, code: str, code_verifier: str, nonce: str, redirect_uri: str
    ) -> IdentityClaims:
        try:
            response = requests.post(
                self._meta()["token_endpoint"],
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "code_verifier": code_verifier,
                },
                timeout=TOKEN_TIMEOUT_SECONDS,
            )
        except requests.RequestException as exc:
            raise GoogleUnavailableError() from exc

        if response.status_code != requests.codes.ok:
            # A bad code, a replayed code, or a redirect_uri mismatch all land
            # here. Never echo the body: it can carry the code back to the caller.
            raise InvalidGoogleTokenError()

        payload = response.json()
        raw_id_token = payload.get("id_token")
        if not raw_id_token:
            raise InvalidGoogleTokenError()

        claims = self._verify(raw_id_token, nonce)
        return IdentityClaims(
            subject=str(claims["sub"]),
            # Empty when id-sync has not stamped this person yet. The caller
            # falls back to matching on email rather than refusing the login.
            employee_id=claims.get("employee_id") or None,
            employee_code=claims.get("employee_code") or None,
            email=normalize_email(str(claims.get("email", ""))),
            email_verified=bool(claims.get("email_verified", False)),
            name=claims.get("name"),
            picture=claims.get("picture"),
            department=claims.get("department"),
        )

    def _verify(self, raw_id_token: str, nonce: str) -> dict[str, Any]:
        try:
            signing_key = self._jwk_client().get_signing_key_from_jwt(raw_id_token)
            claims = jwt.decode(
                raw_id_token,
                signing_key.key,
                algorithms=list(ALLOWED_ALGORITHMS),
                audience=self._client_id,
                issuer=self._issuer,
                options={"require": list(REQUIRED_CLAIMS)},
            )
        except jwt.PyJWTError as exc:
            raise InvalidGoogleTokenError() from exc
        except requests.RequestException as exc:  # JWKS fetch failed
            raise GoogleUnavailableError() from exc

        # PyJWT does not check nonce - it is not part of the JWT spec. Without
        # this, an authorization response captured elsewhere could be replayed
        # into someone else's session.
        if not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
            raise InvalidGoogleTokenError()
        return claims
