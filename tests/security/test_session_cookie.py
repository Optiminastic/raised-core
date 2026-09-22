"""The session cookie's attributes on sign-in and sign-out (spec: Session).

`raise_session` is HttpOnly, SameSite=Lax, Path=/, host-only (no Domain), Secure only in
production, and lives for SESSION_TTL. Sign-out sends the same attributes with Max-Age=0 so the
browser really drops the cookie.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from email.utils import parsedate_to_datetime

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from app.core.clock import utc_now
from app.core.config import AppEnv, Settings
from app.core.constants import SESSION_COOKIE_NAME, SESSION_TTL
from tests.conftest import COMPANY_DOMAIN
from tests.security.support import WEB_CLIENT_HEADERS, AppFactory
from tests.support.fakes import FakeGoogleVerifier, make_identity

CREDENTIAL = "google-credential"
COOKIE_ATTRIBUTE_SEPARATOR = ";"
NAME_VALUE_SEPARATOR = "="
SESSION_MAX_AGE = str(int(SESSION_TTL.total_seconds()))
EXPIRED_MAX_AGE = "0"


@dataclass(frozen=True)
class SetCookie:
    name: str
    value: str
    attributes: dict[str, str | None]
    """Lowercased attribute names; flags such as HttpOnly map to None."""


def parse_set_cookie(header: str) -> SetCookie:
    name_value, *attribute_parts = header.split(COOKIE_ATTRIBUTE_SEPARATOR)
    name, _, value = name_value.strip().partition(NAME_VALUE_SEPARATOR)
    attributes: dict[str, str | None] = {}
    for part in attribute_parts:
        key, separator, attribute_value = part.strip().partition(NAME_VALUE_SEPARATOR)
        attributes[key.lower()] = attribute_value if separator else None
    return SetCookie(name=name, value=value, attributes=attributes)


def session_cookie(response: Response) -> SetCookie:
    headers = response.headers.get_list("set-cookie")
    assert len(headers) == 1, headers
    cookie = parse_set_cookie(headers[0])
    assert cookie.name == SESSION_COOKIE_NAME
    return cookie


def assert_shared_attributes(cookie: SetCookie, *, secure: bool) -> None:
    attributes = cookie.attributes
    assert "httponly" in attributes
    assert attributes.get("samesite", "").lower() == "lax"
    assert attributes.get("path") == "/"
    assert "domain" not in attributes
    assert ("secure" in attributes) is secure


@pytest.fixture(params=[AppEnv.DEVELOPMENT, AppEnv.TEST, AppEnv.PRODUCTION], ids=str)
def app_env(request: pytest.FixtureRequest) -> AppEnv:
    return request.param


@pytest.fixture
def env_client(build_app: AppFactory, settings: Settings, app_env: AppEnv) -> Iterator[TestClient]:
    app = build_app(settings.model_copy(update={"app_env": app_env}))
    with TestClient(app, headers=WEB_CLIENT_HEADERS) as test_client:
        yield test_client


def sign_in(
    client: TestClient, verifier: FakeGoogleVerifier, email: str, **identity: object
) -> Response:
    verifier.register(CREDENTIAL, make_identity(email, **identity))
    return client.post("/api/auth/google", json={"credential": CREDENTIAL})


def test_sign_in_sets_a_host_only_http_only_lax_cookie(
    env_client: TestClient, google_verifier: FakeGoogleVerifier, app_env: AppEnv
) -> None:
    response = sign_in(env_client, google_verifier, "dev@optiminastic.com")

    assert response.status_code == 200
    cookie = session_cookie(response)
    assert cookie.value
    assert cookie.attributes.get("max-age") == SESSION_MAX_AGE
    assert_shared_attributes(cookie, secure=app_env == AppEnv.PRODUCTION)


def test_sign_out_expires_the_cookie_with_the_same_attributes(
    env_client: TestClient, app_env: AppEnv
) -> None:
    response = env_client.post("/api/auth/logout")

    assert response.status_code == 204
    cookie = session_cookie(response)
    assert cookie.value in {"", '""'}
    assert cookie.attributes.get("max-age") == EXPIRED_MAX_AGE
    expires = cookie.attributes.get("expires")
    assert expires is not None and parsedate_to_datetime(expires) <= utc_now()
    assert_shared_attributes(cookie, secure=app_env == AppEnv.PRODUCTION)


def test_signing_out_ends_the_session_in_the_browser(
    client: TestClient, google_verifier: FakeGoogleVerifier
) -> None:
    sign_in(client, google_verifier, "dev@optiminastic.com")
    assert client.get("/api/auth/me").status_code == 200

    client.post("/api/auth/logout")

    assert SESSION_COOKIE_NAME not in client.cookies
    assert client.get("/api/auth/me").status_code == 401


# A deactivated user's rejected sign-in is covered in tests/api/test_auth.py.
@pytest.mark.parametrize(
    ("hosted_domain", "email_verified", "expected_error"),
    [("gmail.com", True, "domain_not_allowed"), (COMPANY_DOMAIN, False, "email_not_verified")],
    ids=["other_domain", "unverified_email"],
)
def test_rejected_google_identity_sets_no_cookie(
    client: TestClient,
    google_verifier: FakeGoogleVerifier,
    hosted_domain: str,
    email_verified: bool,
    expected_error: str,
) -> None:
    response = sign_in(
        client,
        google_verifier,
        "someone@optiminastic.com",
        hosted_domain=hosted_domain,
        email_verified=email_verified,
    )

    assert response.status_code == 403
    assert response.json()["error"] == expected_error
    assert "set-cookie" not in response.headers


def test_forged_google_credential_sets_no_cookie(client: TestClient) -> None:
    response = client.post("/api/auth/google", json={"credential": "forged"})

    assert response.status_code == 401
    assert response.json()["error"] == "invalid_google_token"
    assert "set-cookie" not in response.headers
