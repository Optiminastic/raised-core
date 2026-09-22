"""Token verification in the real OIDC client.

Every case here is a forged or stale token that must not produce a session.
Real RS256 keys and real JWTs: the whole point is the cryptographic check, so a
fake signer would verify nothing.
"""

from __future__ import annotations

import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core.errors import InvalidGoogleTokenError
from app.integrations.oidc import KeycloakOidcClient

ISSUER = "https://id.example.test/realms/optiminastic"
CLIENT_ID = "raise-api"
NONCE = "the-nonce-we-issued"
EMAIL = "priya.nair@optiminastic.com"


def _key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


REAL_KEY = _key()
OTHER_KEY = _key()


def make_token(key: rsa.RSAPrivateKey = REAL_KEY, **overrides: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "sub": "kc-subject-1",
        "iat": now,
        "exp": now + 300,
        "nonce": NONCE,
        "email": EMAIL,
        "email_verified": True,
        "name": "Priya Nair",
        "employee_id": "8f2a4c1e-0000-4000-8000-000000000001",
        "employee_code": "EMP-1042",
        "department": "Design",
    }
    claims.update(overrides)
    return jwt.encode(claims, key, algorithm="RS256")


class StubJwks:
    """Always hands back the public half of REAL_KEY, so a token signed by
    OTHER_KEY fails on signature rather than on key lookup."""

    def __init__(self, key: rsa.RSAPrivateKey) -> None:
        self._key = key

    def get_signing_key_from_jwt(self, _token: str) -> Any:
        class _Signing:
            key = self._key.public_key()

        return _Signing()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> KeycloakOidcClient:
    oidc = KeycloakOidcClient(issuer=ISSUER, client_id=CLIENT_ID, client_secret="s")
    monkeypatch.setattr(
        oidc,
        "_metadata",
        {
            "issuer": ISSUER,
            "authorization_endpoint": f"{ISSUER}/protocol/openid-connect/auth",
            "token_endpoint": f"{ISSUER}/protocol/openid-connect/token",
            "jwks_uri": f"{ISSUER}/protocol/openid-connect/certs",
        },
    )
    monkeypatch.setattr(oidc, "_jwk_client", lambda: StubJwks(REAL_KEY))
    return oidc


def verify(client: KeycloakOidcClient, token: str, nonce: str = NONCE) -> dict[str, Any]:
    return client._verify(token, nonce)


class TestAcceptsAValidToken:
    def test_a_correctly_signed_token_verifies(self, client: KeycloakOidcClient) -> None:
        claims = verify(client, make_token())
        assert claims["email"] == EMAIL
        assert claims["employee_id"] == "8f2a4c1e-0000-4000-8000-000000000001"


class TestRejects:
    def test_a_token_signed_by_the_wrong_key(self, client: KeycloakOidcClient) -> None:
        """Anyone can mint a JWT; only the realm's key makes it real."""
        with pytest.raises(InvalidGoogleTokenError):
            verify(client, make_token(OTHER_KEY))

    def test_an_expired_token(self, client: KeycloakOidcClient) -> None:
        past = int(time.time()) - 3600
        with pytest.raises(InvalidGoogleTokenError):
            verify(client, make_token(exp=past, iat=past - 300))

    def test_a_token_for_a_different_audience(self, client: KeycloakOidcClient) -> None:
        """A token minted for avora-api must not sign anyone into Raise."""
        with pytest.raises(InvalidGoogleTokenError):
            verify(client, make_token(aud="avora-api"))

    def test_a_token_from_a_different_issuer(self, client: KeycloakOidcClient) -> None:
        with pytest.raises(InvalidGoogleTokenError):
            verify(client, make_token(iss="https://evil.example.test/realms/optiminastic"))

    def test_a_nonce_that_does_not_match(self, client: KeycloakOidcClient) -> None:
        """PyJWT does not check nonce - it is not part of the JWT spec. Without
        our own check, a captured authorization response could be replayed."""
        with pytest.raises(InvalidGoogleTokenError):
            verify(client, make_token(nonce="a-nonce-from-another-sign-in"))

    def test_a_missing_nonce(self, client: KeycloakOidcClient) -> None:
        token = jwt.encode(
            {
                "iss": ISSUER,
                "aud": CLIENT_ID,
                "sub": "s",
                "iat": int(time.time()),
                "exp": int(time.time()) + 300,
                "email": EMAIL,
            },
            REAL_KEY,
            algorithm="RS256",
        )
        with pytest.raises(InvalidGoogleTokenError):
            verify(client, token)

    def test_a_token_missing_required_claims(self, client: KeycloakOidcClient) -> None:
        token = jwt.encode(
            {"iss": ISSUER, "aud": CLIENT_ID, "nonce": NONCE}, REAL_KEY, algorithm="RS256"
        )
        with pytest.raises(InvalidGoogleTokenError):
            verify(client, token)

    def test_an_unsigned_token(self, client: KeycloakOidcClient) -> None:
        """The classic alg=none substitution. ALLOWED_ALGORITHMS is what stops it."""
        now = int(time.time())
        token = jwt.encode(
            {
                "iss": ISSUER,
                "aud": CLIENT_ID,
                "sub": "s",
                "iat": now,
                "exp": now + 300,
                "nonce": NONCE,
                "email": EMAIL,
            },
            key="",
            algorithm="none",
        )
        with pytest.raises(InvalidGoogleTokenError):
            verify(client, token)


class TestAuthorizationRequest:
    def test_is_unguessable_and_different_every_time(self, client: KeycloakOidcClient) -> None:
        first = client.authorization_request(redirect_uri="http://localhost/cb")
        second = client.authorization_request(redirect_uri="http://localhost/cb")
        assert first.state != second.state
        assert first.nonce != second.nonce
        assert first.code_verifier != second.code_verifier

    def test_sends_a_pkce_challenge_not_the_verifier(self, client: KeycloakOidcClient) -> None:
        """The verifier must never travel through the browser - that is the whole
        point of PKCE."""
        request = client.authorization_request(redirect_uri="http://localhost/cb")
        assert "code_challenge_method=S256" in request.url
        assert request.code_verifier not in request.url

    def test_hints_google_so_the_realm_login_form_is_skipped(
        self, client: KeycloakOidcClient
    ) -> None:
        request = client.authorization_request(redirect_uri="http://localhost/cb")
        assert "kc_idp_hint=google" in request.url
