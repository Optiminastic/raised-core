"""Fixtures for the security tests.

Requests run against the test database inside a rolled-back transaction, Google is the fake
verifier, and sessions are minted with the test secret only.
"""

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.dependencies import get_session
from app.core.config import Settings
from app.db.database import Database
from app.main import create_app
from tests.security.support import WEB_CLIENT_HEADERS, AppFactory
from tests.support.fakes import FakeGoogleVerifier

@pytest.fixture
def google_verifier() -> FakeGoogleVerifier:
    return FakeGoogleVerifier()


@pytest.fixture
def build_app(
    migrated_database: Database, db_session: Session, google_verifier: FakeGoogleVerifier
) -> AppFactory:
    """Builds the real app for the given settings, sharing the test's database session."""

    def build(app_settings: Settings) -> FastAPI:
        app = create_app(app_settings, database=migrated_database, google_verifier=google_verifier)

        def override_session() -> Iterator[Session]:
            try:
                yield db_session
            except Exception:
                db_session.rollback()
                raise

        app.dependency_overrides[get_session] = override_session
        return app

    return build


@pytest.fixture
def app(build_app: AppFactory, settings: Settings) -> FastAPI:
    return build_app(settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    """Behaves like the Raise web app: sends the client header on every request."""
    with TestClient(app, headers=WEB_CLIENT_HEADERS) as test_client:
        yield test_client


@pytest.fixture
def raw_client(app: FastAPI) -> Iterator[TestClient]:
    """Behaves like another site or a script: sends no Raise client header."""
    with TestClient(app) as test_client:
        yield test_client
