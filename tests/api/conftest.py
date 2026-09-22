from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.dependencies import get_session
from pydantic import SecretStr

from app.core.config import AuthMode, Settings
from app.core.constants import CLIENT_HEADER_NAME, CLIENT_HEADER_VALUE
from app.db.database import Database
from app.integrations.email.recording import RecordingEmailSender
from app.integrations.storage.memory import InMemoryFileStorage
from app.main import create_app
from tests.support.fakes import FakeGoogleVerifier, FakeOidcClient

WEB_CLIENT_HEADERS = {CLIENT_HEADER_NAME: CLIENT_HEADER_VALUE}
INTERNAL_SECRET = "test-internal-secret-value"


@pytest.fixture
def google_verifier() -> FakeGoogleVerifier:
    return FakeGoogleVerifier()


@pytest.fixture
def oidc_client() -> FakeOidcClient:
    return FakeOidcClient()


@pytest.fixture
def oidc_settings(settings: Settings) -> Settings:
    """Settings with Optiminastic ID turned on alongside the legacy Google route."""
    return settings.model_copy(
        update={
            "auth_mode": AuthMode.BOTH,
            "oidc_issuer": "https://id.example.test/realms/optiminastic",
            "oidc_client_id": "raise-api",
            "oidc_client_secret": SecretStr("test-client-secret"),
            "oidc_redirect_uri": "http://testserver/api/auth/callback",
            "internal_api_secret": SecretStr(INTERNAL_SECRET),
        }
    )


@pytest.fixture
def oidc_app_client(
    oidc_settings: Settings,
    migrated_database: Database,
    db_session: Session,
    google_verifier: FakeGoogleVerifier,
    oidc_client: FakeOidcClient,
) -> Iterator[TestClient]:
    """Client for the Optiminastic ID flow. Redirects are NOT followed: the
    assertions are about where it sends you and what it sets on the way."""
    app = create_app(
        oidc_settings,
        database=migrated_database,
        google_verifier=google_verifier,
        oidc_client=oidc_client,
    )

    def override_session() -> Iterator[Session]:
        try:
            yield db_session
        except Exception:
            db_session.rollback()
            raise

    app.dependency_overrides[get_session] = override_session
    with TestClient(app, headers=WEB_CLIENT_HEADERS, follow_redirects=False) as test_client:
        yield test_client


@pytest.fixture
def file_storage() -> InMemoryFileStorage:
    return InMemoryFileStorage()


@pytest.fixture
def email_sender() -> RecordingEmailSender:
    return RecordingEmailSender()


@pytest.fixture
def bare_client(settings: Settings, google_verifier: FakeGoogleVerifier) -> Iterator[TestClient]:
    """App client for tests that never touch the database."""
    app = create_app(settings, google_verifier=google_verifier)
    with TestClient(app, headers=WEB_CLIENT_HEADERS) as client:
        yield client


@pytest.fixture
def client(
    settings: Settings,
    migrated_database: Database,
    db_session: Session,
    google_verifier: FakeGoogleVerifier,
    file_storage: InMemoryFileStorage,
    email_sender: RecordingEmailSender,
) -> Iterator[TestClient]:
    """App client whose requests share one database session that is rolled back after the test."""
    app = create_app(
        settings,
        database=migrated_database,
        google_verifier=google_verifier,
        file_storage=file_storage,
        email_sender=email_sender,
    )

    def override_session() -> Iterator[Session]:
        try:
            yield db_session
        except Exception:
            db_session.rollback()
            raise

    app.dependency_overrides[get_session] = override_session
    with TestClient(app, headers=WEB_CLIENT_HEADERS) as test_client:
        yield test_client
