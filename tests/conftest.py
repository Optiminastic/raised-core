"""Shared fixtures. Database fixtures need `docker compose up -d db` (see README)."""

import os
from collections.abc import Iterator

import pytest
from sqlalchemy.orm import Session

from app.core.config import AppEnv, Settings
from app.db.database import Database
from app.db.migrations import upgrade_database

DEFAULT_TEST_DATABASE_URL = (
    "postgresql+psycopg://raise:raise_local_password@localhost:5545/raise_test"
)
TEST_SESSION_SECRET = "test-session-secret-with-at-least-32-characters"
TEST_GOOGLE_CLIENT_ID = "test-google-client-id"
TEST_TECH_LEAD_EMAIL = "tech.lead@optiminastic.com"
TEST_FRONTEND_ORIGIN = "http://localhost:3002"
COMPANY_DOMAIN = "optiminastic.com"


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings(
        _env_file=None,
        app_env=AppEnv.TEST,
        database_url=os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL),
        session_secret=TEST_SESSION_SECRET,
        google_client_id=TEST_GOOGLE_CLIENT_ID,
        allowed_google_domain=COMPANY_DOMAIN,
        tech_lead_email=TEST_TECH_LEAD_EMAIL,
        frontend_origin=TEST_FRONTEND_ORIGIN,
    )


@pytest.fixture(scope="session")
def migrated_database(settings: Settings) -> Iterator[Database]:
    upgrade_database(settings.database_url)
    database = Database(settings.database_url)
    yield database
    database.dispose()


@pytest.fixture
def db_session(migrated_database: Database) -> Iterator[Session]:
    """A session whose work is rolled back after the test, even when the code under test commits."""
    connection = migrated_database.engine.connect()
    transaction = connection.begin()
    session = Session(
        bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()
