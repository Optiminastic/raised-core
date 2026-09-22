"""Sign-in through Optiminastic ID.

Covers the happy path and every guard that stands between a stolen or forged
authorization response and a session cookie.
"""

from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.constants import OIDC_TX_COOKIE_NAME, SESSION_COOKIE_NAME
from app.domain.enums import UserStatus
from app.models import User
from tests.support.factories import create_user
from tests.support.fakes import FakeOidcClient, make_claims

EMPLOYEE_ID = "8f2a4c1e-0000-4000-8000-000000000001"
EMPLOYEE_EMAIL = "priya.nair@optiminastic.com"


def assert_bounced_to_login(response, reason: str | None = None) -> None:
    """A failed sign-in redirects to the login page carrying a reason.

    The callback is reached by a browser redirect, so raising would put a JSON
    error document in the address bar. What must hold is that NO session cookie
    is issued.
    """
    assert response.status_code == 302, response.text[:200]
    assert SESSION_COOKIE_NAME not in response.cookies
    destination = response.headers["location"]
    assert "/login?error=" in destination, destination
    if reason:
        assert f"error={reason}" in destination, destination


def begin(client: TestClient) -> tuple[str, str]:
    """Start sign-in; return (state, the tx cookie value)."""
    response = client.get("/api/auth/login")
    assert response.status_code == 302
    tx = response.cookies.get(OIDC_TX_COOKIE_NAME)
    assert tx, "login must set the transaction cookie"
    return response.headers["location"], tx


class TestBeginSignIn:
    def test_redirects_to_the_identity_provider(self, oidc_app_client: TestClient) -> None:
        location, _ = begin(oidc_app_client)
        assert location.startswith("https://id.example.test/auth")

    def test_sets_an_httponly_transaction_cookie(self, oidc_app_client: TestClient) -> None:
        response = oidc_app_client.get("/api/auth/login")
        header = response.headers["set-cookie"]
        assert OIDC_TX_COOKIE_NAME in header
        assert "HttpOnly" in header
        # Strict would make the browser withhold this on the cross-site callback,
        # and every sign-in would fail with a state mismatch.
        assert "SameSite=lax" in header.lower().replace("samesite=lax", "SameSite=lax")

    def test_no_session_is_issued_before_the_callback(self, oidc_app_client: TestClient) -> None:
        response = oidc_app_client.get("/api/auth/login")
        assert SESSION_COOKIE_NAME not in response.cookies


class TestCompleteSignIn:
    def test_creates_a_user_and_issues_a_session(
        self, oidc_app_client: TestClient, oidc_client: FakeOidcClient, db_session: Session
    ) -> None:
        begin(oidc_app_client)
        issued = oidc_client.issued[-1]
        oidc_client.register(
            "good-code",
            make_claims(EMPLOYEE_EMAIL, employee_id=EMPLOYEE_ID, employee_code="EMP-1042"),
        )

        response = oidc_app_client.get(
            "/api/auth/callback", params={"code": "good-code", "state": issued.state}
        )

        assert response.status_code == 302
        assert response.cookies.get(SESSION_COOKIE_NAME)
        user = db_session.query(User).filter(User.email == EMPLOYEE_EMAIL).one()
        assert str(user.identity_id) == EMPLOYEE_ID
        assert user.status == UserStatus.ACTIVE

    def test_binds_identity_to_a_user_who_already_exists_by_email(
        self, oidc_app_client: TestClient, oidc_client: FakeOidcClient, db_session: Session
    ) -> None:
        existing = create_user(db_session, email=EMPLOYEE_EMAIL)
        assert existing.identity_id is None
        begin(oidc_app_client)
        issued = oidc_client.issued[-1]
        oidc_client.register("c", make_claims(EMPLOYEE_EMAIL, employee_id=EMPLOYEE_ID))

        oidc_app_client.get("/api/auth/callback", params={"code": "c", "state": issued.state})

        db_session.refresh(existing)
        assert str(existing.identity_id) == EMPLOYEE_ID

    def test_signs_in_without_an_employee_id(
        self, oidc_app_client: TestClient, oidc_client: FakeOidcClient, db_session: Session
    ) -> None:
        """id-sync has not stamped anyone yet. The sign-in must still work and
        fall back to matching on email, leaving identity_id NULL."""
        begin(oidc_app_client)
        issued = oidc_client.issued[-1]
        oidc_client.register("c", make_claims(EMPLOYEE_EMAIL, employee_id=None))

        response = oidc_app_client.get(
            "/api/auth/callback", params={"code": "c", "state": issued.state}
        )

        assert response.status_code == 302
        user = db_session.query(User).filter(User.email == EMPLOYEE_EMAIL).one()
        assert user.identity_id is None

    def test_deactivated_user_cannot_sign_back_in(
        self, oidc_app_client: TestClient, oidc_client: FakeOidcClient, db_session: Session
    ) -> None:
        create_user(db_session, email=EMPLOYEE_EMAIL, status=UserStatus.DEACTIVATED)
        begin(oidc_app_client)
        issued = oidc_client.issued[-1]
        oidc_client.register("c", make_claims(EMPLOYEE_EMAIL, employee_id=EMPLOYEE_ID))

        response = oidc_app_client.get(
            "/api/auth/callback", params={"code": "c", "state": issued.state}
        )

        assert_bounced_to_login(response)


class TestCallbackGuards:
    """Each of these is the only thing standing between a forged response and a
    session, so each gets its own test."""

    @pytest.fixture(autouse=True)
    def _started(self, oidc_app_client: TestClient, oidc_client: FakeOidcClient) -> None:
        begin(oidc_app_client)
        oidc_client.register("good-code", make_claims(EMPLOYEE_EMAIL, employee_id=EMPLOYEE_ID))

    def test_state_mismatch_is_refused(
        self, oidc_app_client: TestClient, oidc_client: FakeOidcClient
    ) -> None:
        response = oidc_app_client.get(
            "/api/auth/callback", params={"code": "good-code", "state": "not-the-issued-state"}
        )
        assert_bounced_to_login(response)

    def test_missing_transaction_cookie_is_refused(
        self, oidc_app_client: TestClient, oidc_client: FakeOidcClient
    ) -> None:
        issued = oidc_client.issued[-1]
        oidc_app_client.cookies.delete(OIDC_TX_COOKIE_NAME)
        response = oidc_app_client.get(
            "/api/auth/callback", params={"code": "good-code", "state": issued.state}
        )
        assert_bounced_to_login(response)

    def test_tampered_transaction_cookie_is_refused(
        self, oidc_app_client: TestClient, oidc_client: FakeOidcClient
    ) -> None:
        issued = oidc_client.issued[-1]
        oidc_app_client.cookies.set(OIDC_TX_COOKIE_NAME, "not-base64-at-all!!")
        response = oidc_app_client.get(
            "/api/auth/callback", params={"code": "good-code", "state": issued.state}
        )
        assert_bounced_to_login(response)

    def test_unknown_code_is_refused(
        self, oidc_app_client: TestClient, oidc_client: FakeOidcClient
    ) -> None:
        issued = oidc_client.issued[-1]
        response = oidc_app_client.get(
            "/api/auth/callback", params={"code": "never-issued", "state": issued.state}
        )
        assert_bounced_to_login(response)

    def test_missing_code_is_refused(
        self, oidc_app_client: TestClient, oidc_client: FakeOidcClient
    ) -> None:
        issued = oidc_client.issued[-1]
        response = oidc_app_client.get("/api/auth/callback", params={"state": issued.state})
        assert_bounced_to_login(response)

    def test_email_outside_the_company_domain_is_refused(
        self, oidc_app_client: TestClient, oidc_client: FakeOidcClient
    ) -> None:
        """Even though Optiminastic ID issued the token. The realm restricts the
        domain too, but this check is what holds if the realm is misconfigured."""
        issued = oidc_client.issued[-1]
        oidc_client.register("outsider", make_claims("someone@gmail.com", employee_id=EMPLOYEE_ID))
        response = oidc_app_client.get(
            "/api/auth/callback", params={"code": "outsider", "state": issued.state}
        )
        assert_bounced_to_login(response, reason="domain_not_allowed")

    def test_unverified_email_is_refused(
        self, oidc_app_client: TestClient, oidc_client: FakeOidcClient
    ) -> None:
        issued = oidc_client.issued[-1]
        oidc_client.register("unverified", make_claims(EMPLOYEE_EMAIL, email_verified=False))
        response = oidc_app_client.get(
            "/api/auth/callback", params={"code": "unverified", "state": issued.state}
        )
        assert_bounced_to_login(response)


class TestOpenRedirect:
    @pytest.mark.parametrize(
        "hostile",
        ["//evil.example.com", "https://evil.example.com/steal", "http:/evil.example.com"],
    )
    def test_off_site_next_is_discarded(
        self, oidc_app_client: TestClient, oidc_client: FakeOidcClient, hostile: str
    ) -> None:
        """The callback is a fresh open-redirect surface: an attacker who chooses
        where sign-in lands can bounce a freshly authenticated user off-site."""
        oidc_app_client.get("/api/auth/login", params={"next": hostile})
        issued = oidc_client.issued[-1]
        oidc_client.register("c", make_claims(EMPLOYEE_EMAIL, employee_id=EMPLOYEE_ID))

        response = oidc_app_client.get(
            "/api/auth/callback", params={"code": "c", "state": issued.state}
        )

        destination = response.headers["location"]
        assert "evil.example.com" not in destination
        assert urlsplit(destination).netloc == urlsplit("http://localhost:3002").netloc

    def test_same_site_next_is_kept(
        self, oidc_app_client: TestClient, oidc_client: FakeOidcClient
    ) -> None:
        oidc_app_client.get("/api/auth/login", params={"next": "/tickets/RAI-12"})
        issued = oidc_client.issued[-1]
        oidc_client.register("c", make_claims(EMPLOYEE_EMAIL, employee_id=EMPLOYEE_ID))

        response = oidc_app_client.get(
            "/api/auth/callback", params={"code": "c", "state": issued.state}
        )

        assert response.headers["location"].endswith("/tickets/RAI-12")


class TestAuthModeFlag:
    def test_oidc_routes_are_refused_when_auth_mode_is_legacy(self, client: TestClient) -> None:
        """The default fixture runs AUTH_MODE=legacy, so the new routes must be
        closed - that is what makes rollback one environment variable."""
        assert client.get("/api/auth/login", follow_redirects=False).status_code == 403
        assert client.get("/api/auth/callback", params={"code": "x", "state": "y"}).status_code == 403


def _query(url: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(url).query)
