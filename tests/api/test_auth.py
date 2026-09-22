from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.config import Settings
from app.core.constants import AUTH_RATE_LIMIT_PER_MINUTE, SESSION_COOKIE_NAME, SESSION_TTL
from app.core.security import create_session_token
from app.domain.enums import UserStatus
from tests.support.factories import create_user, sign_in_as
from tests.support.fakes import FakeGoogleVerifier, make_identity

CREDENTIAL = "google-credential"
FORGED_CREDENTIAL = "forged-credential"


def sign_in_with_google(
    client: TestClient, google_verifier: FakeGoogleVerifier, email: str, **identity: object
) -> Response:
    google_verifier.register(CREDENTIAL, make_identity(email, **identity))
    return client.post("/api/auth/google", json={"credential": CREDENTIAL})


class TestGoogleSignIn:
    def test_first_sign_in_creates_an_active_user_and_sets_the_session_cookie(
        self, client: TestClient, google_verifier: FakeGoogleVerifier
    ) -> None:
        response = sign_in_with_google(
            client, google_verifier, "New.Dev@optiminastic.com", name="New Dev"
        )

        body = response.json()
        assert response.status_code == 200
        assert body["email"] == "new.dev@optiminastic.com"
        assert body["display_name"] == "New Dev"
        assert body["status"] == "active"
        assert body["is_tech_lead"] is False
        assert body["created_at"].endswith("Z")
        assert body["last_login_at"].endswith("Z")
        cookie = response.headers["set-cookie"]
        assert cookie.startswith(f"{SESSION_COOKIE_NAME}=")
        assert "HttpOnly" in cookie
        assert "SameSite=lax" in cookie
        assert f"Max-Age={int(SESSION_TTL.total_seconds())}" in cookie
        assert "Secure" not in cookie

    def test_session_cookie_signs_the_user_in(
        self, client: TestClient, google_verifier: FakeGoogleVerifier
    ) -> None:
        sign_in_with_google(client, google_verifier, "dev@optiminastic.com")

        response = client.get("/api/auth/me")

        assert response.status_code == 200
        assert response.json()["email"] == "dev@optiminastic.com"

    def test_invited_user_becomes_active_on_first_sign_in(
        self, client: TestClient, google_verifier: FakeGoogleVerifier, db_session: Session
    ) -> None:
        invited = create_user(
            db_session,
            email="invited@optiminastic.com",
            display_name="Placeholder",
            status=UserStatus.INVITED,
        )

        response = sign_in_with_google(
            client, google_verifier, "invited@optiminastic.com", name="Real Name"
        )

        body = response.json()
        assert response.status_code == 200
        assert body["id"] == str(invited.id)
        assert body["display_name"] == "Real Name"
        assert body["status"] == "active"

    def test_deactivated_user_cannot_sign_in(
        self, client: TestClient, google_verifier: FakeGoogleVerifier, db_session: Session
    ) -> None:
        create_user(db_session, email="gone@optiminastic.com", status=UserStatus.DEACTIVATED)

        response = sign_in_with_google(client, google_verifier, "gone@optiminastic.com")

        assert response.status_code == 403
        assert response.json()["error"] == "user_deactivated"
        assert "set-cookie" not in response.headers

    @pytest.mark.parametrize("hosted_domain", [None, "gmail.com"])
    def test_accounts_outside_the_company_domain_are_rejected(
        self, client: TestClient, google_verifier: FakeGoogleVerifier, hosted_domain: str | None
    ) -> None:
        response = sign_in_with_google(
            client, google_verifier, "someone@optiminastic.com", hosted_domain=hosted_domain
        )

        assert response.status_code == 403
        assert response.json() == {
            "error": "domain_not_allowed",
            "detail": "Sign in with your @optiminastic.com Google account.",
        }

    def test_unverified_email_is_rejected(
        self, client: TestClient, google_verifier: FakeGoogleVerifier
    ) -> None:
        response = sign_in_with_google(
            client, google_verifier, "dev@optiminastic.com", email_verified=False
        )

        assert response.status_code == 403
        assert response.json()["error"] == "email_not_verified"

    def test_unknown_credential_is_rejected(self, client: TestClient) -> None:
        response = client.post("/api/auth/google", json={"credential": FORGED_CREDENTIAL})

        assert response.status_code == 401
        assert response.json()["error"] == "invalid_google_token"

    def test_tech_lead_email_bootstraps_the_first_tech_lead(
        self, client: TestClient, google_verifier: FakeGoogleVerifier, settings: Settings
    ) -> None:
        response = sign_in_with_google(client, google_verifier, settings.tech_lead_email)

        assert response.json()["is_tech_lead"] is True

    def test_tech_lead_email_is_not_promoted_once_a_tech_lead_exists(
        self,
        client: TestClient,
        google_verifier: FakeGoogleVerifier,
        settings: Settings,
        db_session: Session,
    ) -> None:
        create_user(db_session, is_tech_lead=True)

        response = sign_in_with_google(client, google_verifier, settings.tech_lead_email)

        assert response.json()["is_tech_lead"] is False

    def test_sign_in_is_rate_limited_per_client(self, client: TestClient) -> None:
        for _ in range(AUTH_RATE_LIMIT_PER_MINUTE):
            attempt = client.post("/api/auth/google", json={"credential": FORGED_CREDENTIAL})
            assert attempt.status_code == 401

        response = client.post("/api/auth/google", json={"credential": FORGED_CREDENTIAL})

        assert response.status_code == 429
        assert response.json()["error"] == "rate_limited"


class TestSession:
    def test_me_requires_a_session(self, client: TestClient) -> None:
        response = client.get("/api/auth/me")

        assert response.status_code == 401
        assert response.json()["error"] == "not_authenticated"

    def test_me_returns_the_signed_in_user(
        self, client: TestClient, settings: Settings, db_session: Session
    ) -> None:
        user = create_user(db_session, email="me@optiminastic.com")
        sign_in_as(client, settings, user)

        response = client.get("/api/auth/me")

        assert response.status_code == 200
        assert response.json()["id"] == str(user.id)

    def test_expired_session_is_reported(
        self, client: TestClient, settings: Settings, db_session: Session
    ) -> None:
        user = create_user(db_session)
        issued_at = utc_now() - SESSION_TTL - timedelta(minutes=1)
        token = create_session_token(user.id, settings.session_secret.get_secret_value(), issued_at)
        client.cookies.set(SESSION_COOKIE_NAME, token)

        response = client.get("/api/auth/me")

        assert response.status_code == 401
        assert response.json()["error"] == "session_expired"

    def test_tampered_session_is_rejected(self, client: TestClient) -> None:
        client.cookies.set(SESSION_COOKIE_NAME, "tampered")

        response = client.get("/api/auth/me")

        assert response.status_code == 401
        assert response.json()["error"] == "not_authenticated"

    def test_deactivated_user_session_stops_working(
        self, client: TestClient, settings: Settings, db_session: Session
    ) -> None:
        user = create_user(db_session)
        sign_in_as(client, settings, user)
        user.status = UserStatus.DEACTIVATED
        db_session.commit()

        response = client.get("/api/auth/me")

        assert response.status_code == 401
        assert response.json()["error"] == "not_authenticated"

    def test_sign_out_clears_the_cookie_even_without_a_session(self, client: TestClient) -> None:
        response = client.post("/api/auth/logout")

        assert response.status_code == 204
        cookie = response.headers["set-cookie"]
        assert cookie.startswith(f"{SESSION_COOKIE_NAME}=")
        assert "Max-Age=0" in cookie
