"""Errors never expose internals to callers, and logs never keep personal data (spec: Errors,
Logging).

Unexpected failures return the generic `internal_error` body. The log keeps the request, the
exception types, and the stack frames, but no exception messages: those can quote SQL
parameters, PostgreSQL key values, or request data such as email addresses.
The failing routes below exist only on the app instance built for each test.
"""

import logging
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.domain.enums import UserStatus
from app.models import User
from tests.security.support import WEB_CLIENT_HEADERS
from tests.support.factories import create_user, sign_in_as

ERRORS_LOGGER = "raise.errors"
LEAKED_EMAIL = "leaky.person@optiminastic.com"
SUBMITTED_MARKER = "submitted-marker-7f3a"
GENERIC_ERROR = {"error": "internal_error", "detail": "Something went wrong. Try again later."}
INTERNAL_DETAILS = ("Traceback", "sqlalchemy", "psycopg", "SELECT", "INSERT", 'File "', ".py")
RUNTIME_ERROR_PATH = "/api/test-only/runtime-error"
DUPLICATE_USER_PATH = "/api/test-only/duplicate-user"
BAD_SQL_PATH = "/api/test-only/bad-sql"


@pytest.fixture
def failing_client(app: FastAPI, db_session: Session) -> Iterator[TestClient]:
    @app.get(RUNTIME_ERROR_PATH)
    def fail_with_a_runtime_error() -> None:
        raise RuntimeError(f"Could not notify {LEAKED_EMAIL}")

    @app.post(DUPLICATE_USER_PATH)
    def insert_a_duplicate_user() -> None:
        for _ in range(2):
            db_session.add(User(email=LEAKED_EMAIL, display_name="Leaky", status=UserStatus.ACTIVE))
            db_session.flush()

    @app.get(BAD_SQL_PATH)
    def run_broken_sql() -> None:
        db_session.execute(
            text("SELECT missing_column FROM users WHERE email = :email"), {"email": LEAKED_EMAIL}
        )

    with TestClient(app, headers=WEB_CLIENT_HEADERS, raise_server_exceptions=False) as client:
        yield client


@pytest.mark.parametrize(
    ("method", "path", "exception_type"),
    [
        ("GET", RUNTIME_ERROR_PATH, "RuntimeError"),
        ("POST", DUPLICATE_USER_PATH, "IntegrityError"),
        ("GET", BAD_SQL_PATH, "ProgrammingError"),
    ],
    ids=["runtime_error", "unique_violation", "broken_sql"],
)
def test_unexpected_errors_hide_internals_from_callers_and_personal_data_from_logs(
    failing_client: TestClient,
    caplog: pytest.LogCaptureFixture,
    method: str,
    path: str,
    exception_type: str,
) -> None:
    caplog.set_level(logging.ERROR, logger=ERRORS_LOGGER)

    response = failing_client.request(method, path)

    assert response.status_code == 500
    assert response.json() == GENERIC_ERROR
    for detail in (*INTERNAL_DETAILS, LEAKED_EMAIL):
        assert detail not in response.text
    logged = "\n".join(
        record.getMessage() for record in caplog.records if record.name == ERRORS_LOGGER
    )
    assert f"{method} {path}" in logged
    assert exception_type in logged
    assert LEAKED_EMAIL not in logged
    assert "leaky.person" not in caplog.text


def test_the_app_does_not_run_in_debug_mode(app: FastAPI) -> None:
    assert app.debug is False


@pytest.mark.parametrize(
    ("method", "path_template", "payload"),
    [
        ("POST", "/api/users", {"email": f"not-an-email-{SUBMITTED_MARKER}"}),
        ("PATCH", "/api/users/{user_id}", {"status": SUBMITTED_MARKER}),
        ("PATCH", f"/api/users/{SUBMITTED_MARKER}", {"status": "active"}),
    ],
    ids=["invalid_email", "invalid_choice", "invalid_path_id"],
)
def test_validation_errors_do_not_echo_submitted_values(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    method: str,
    path_template: str,
    payload: dict[str, object],
) -> None:
    tech_lead = create_user(db_session, is_tech_lead=True)
    sign_in_as(client, settings, tech_lead)

    response = client.request(
        method, path_template.format(user_id=tech_lead.id), json=payload
    )

    assert response.status_code == 422
    assert response.json()["error"] == "validation_error"
    assert SUBMITTED_MARKER not in response.text


def test_malformed_json_does_not_echo_the_body(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    sign_in_as(client, settings, create_user(db_session, is_tech_lead=True))

    response = client.post(
        "/api/users",
        content=f'{{"email": "{SUBMITTED_MARKER}'.encode(),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert SUBMITTED_MARKER not in response.text
