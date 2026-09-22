import pytest
from google.auth.exceptions import TransportError

from app.core.errors import GoogleUnavailableError, InvalidGoogleTokenError
from app.domain.users import GoogleIdentity
from app.integrations import google_auth
from app.integrations.google_auth import GoogleIdTokenVerifier

CLIENT_ID = "test-client-id"


def test_maps_verified_claims_to_an_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_verify(credential: str, request: object, audience: str) -> dict[str, object]:
        captured["credential"] = credential
        captured["audience"] = audience
        return {
            "sub": "12345",
            "email": "Dev.One@Optiminastic.com",
            "email_verified": True,
            "hd": "optiminastic.com",
            "name": "Dev One",
            "picture": "https://lh3.googleusercontent.com/a/dev",
        }

    monkeypatch.setattr(google_auth.id_token, "verify_oauth2_token", fake_verify)

    identity = GoogleIdTokenVerifier(CLIENT_ID).verify("credential-value")

    assert captured == {"credential": "credential-value", "audience": CLIENT_ID}
    assert identity == GoogleIdentity(
        subject="12345",
        email="dev.one@optiminastic.com",
        email_verified=True,
        hosted_domain="optiminastic.com",
        name="Dev One",
        picture="https://lh3.googleusercontent.com/a/dev",
    )


def test_invalid_token_raises_invalid_google_token(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_verify(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise ValueError("Token expired")

    monkeypatch.setattr(google_auth.id_token, "verify_oauth2_token", fake_verify)

    with pytest.raises(InvalidGoogleTokenError):
        GoogleIdTokenVerifier(CLIENT_ID).verify("credential-value")


def test_transport_failure_raises_google_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_verify(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise TransportError("connection reset")

    monkeypatch.setattr(google_auth.id_token, "verify_oauth2_token", fake_verify)

    with pytest.raises(GoogleUnavailableError):
        GoogleIdTokenVerifier(CLIENT_ID).verify("credential-value")
