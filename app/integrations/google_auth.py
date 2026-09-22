from typing import Protocol

from google.auth.exceptions import TransportError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

from app.core.errors import GoogleUnavailableError, InvalidGoogleTokenError
from app.domain.users import GoogleIdentity, normalize_email


class GoogleTokenVerifier(Protocol):
    def verify(self, credential: str) -> GoogleIdentity: ...


class GoogleIdTokenVerifier:
    """Verifies Google Identity Services ID tokens (signature, audience, issuer, expiry)."""

    def __init__(self, client_id: str) -> None:
        self._client_id = client_id
        self._request = google_requests.Request()

    def verify(self, credential: str) -> GoogleIdentity:
        try:
            claims = id_token.verify_oauth2_token(
                credential, self._request, audience=self._client_id
            )
        except TransportError as exc:
            raise GoogleUnavailableError() from exc
        except ValueError as exc:
            raise InvalidGoogleTokenError() from exc

        return GoogleIdentity(
            subject=str(claims["sub"]),
            email=normalize_email(str(claims.get("email", ""))),
            email_verified=bool(claims.get("email_verified", False)),
            hosted_domain=claims.get("hd"),
            name=claims.get("name"),
            picture=claims.get("picture"),
        )
