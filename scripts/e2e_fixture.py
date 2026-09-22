"""End-to-end test fixture. Run from backend/: python -m scripts.e2e_fixture

Playwright's global setup (frontend/e2e/global-setup.ts) runs this before the browser tests.
It migrates the e2e database to head, empties every application table, creates one active
user per e2e role, and prints JSON with each user's session token on standard output.

Safety rails:
- Settings come only from the process environment; backend/.env is never read.
- It refuses to run unless APP_ENV=test and the database name ends with "_e2e", so it can
  never empty the development or integration test databases.
- Tokens are signed with the SESSION_SECRET in the environment, which the e2e stack sets
  to a test-only value. Only the JSON on standard output contains them; nothing is logged.
"""

import json
import sys
from dataclasses import dataclass
from datetime import datetime

from pydantic import ValidationError
from sqlalchemy import Connection, make_url, text
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.config import AppEnv, Settings
from app.core.constants import (
    SESSION_COOKIE_NAME,
    SESSION_COOKIE_PATH,
    SESSION_COOKIE_SAMESITE,
    SESSION_TTL,
)
from app.core.security import create_session_token
from app.db.database import Database
from app.db.migrations import upgrade_database
from app.domain.enums import UserStatus
from app.models import User

EXIT_OK = 0
EXIT_REFUSED = 1

E2E_DATABASE_SUFFIX = "_e2e"
ALEMBIC_VERSION_TABLE = "alembic_version"
PUBLIC_SCHEMA = "public"
GOOGLE_SUBJECT_PREFIX = "e2e-google-sub-"
JSON_INDENT = 2


class FixtureRefusedError(Exception):
    """The fixture only runs against a test environment and an e2e database."""


@dataclass(frozen=True)
class E2eRole:
    """One signed-in persona. The tech lead ignores `local_part` and uses TECH_LEAD_EMAIL."""

    name: str
    local_part: str
    display_name: str
    is_tech_lead: bool = False


TECH_LEAD_ROLE = "tech_lead"
E2E_ROLES = (
    E2eRole(TECH_LEAD_ROLE, "e2e.tech.lead", "E2E Tech Lead", is_tech_lead=True),
    E2eRole("project_lead", "e2e.project.lead", "E2E Project Lead"),
    E2eRole("developer", "e2e.developer", "E2E Developer"),
    E2eRole("reporter", "e2e.reporter", "E2E Reporter"),
)


def ensure_e2e_target(settings: Settings) -> None:
    if settings.app_env != AppEnv.TEST:
        raise FixtureRefusedError(
            f"Refusing to run: APP_ENV is '{settings.app_env}'. "
            "The e2e fixture only runs with APP_ENV=test."
        )
    database_name = make_url(settings.database_url).database or ""
    if not database_name.endswith(E2E_DATABASE_SUFFIX):
        raise FixtureRefusedError(
            f"Refusing to run: database '{database_name}' does not end with "
            f"'{E2E_DATABASE_SUFFIX}'. The e2e fixture empties every table."
        )


def reset_application_data(connection: Connection) -> None:
    """Truncate every application table in one statement (Alembic's version table is kept)."""
    table_names = connection.execute(
        text(
            "SELECT tablename FROM pg_tables "
            "WHERE schemaname = :schema AND tablename <> :version_table ORDER BY tablename"
        ),
        {"schema": PUBLIC_SCHEMA, "version_table": ALEMBIC_VERSION_TABLE},
    ).scalars()
    quote = connection.dialect.identifier_preparer.quote
    tables = ", ".join(quote(name) for name in table_names)
    if tables:
        connection.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))


def role_email(role: E2eRole, settings: Settings) -> str:
    if role.is_tech_lead:
        return settings.tech_lead_email
    return f"{role.local_part}@{settings.allowed_google_domain}"


def create_e2e_users(session: Session, settings: Settings) -> dict[str, User]:
    users = {
        role.name: User(
            email=role_email(role, settings),
            display_name=role.display_name,
            status=UserStatus.ACTIVE,
            is_tech_lead=role.is_tech_lead,
            google_sub=f"{GOOGLE_SUBJECT_PREFIX}{role.name}",
        )
        for role in E2E_ROLES
    }
    session.add_all(users.values())
    session.commit()
    return users


def session_payload(users: dict[str, User], settings: Settings, now: datetime) -> dict[str, object]:
    secret = settings.session_secret.get_secret_value()
    expires_at = int((now + SESSION_TTL).timestamp())
    return {
        "session_cookie": {
            "name": SESSION_COOKIE_NAME,
            "path": SESSION_COOKIE_PATH,
            "same_site": SESSION_COOKIE_SAMESITE,
            "http_only": True,
            "secure": settings.cookie_secure,
            "expires_at": expires_at,
        },
        "users": {
            role: {
                "id": str(user.id),
                "email": user.email,
                "display_name": user.display_name,
                "session_token": create_session_token(user.id, secret, now),
            }
            for role, user in users.items()
        },
    }


def prepare_e2e_database(settings: Settings) -> dict[str, object]:
    ensure_e2e_target(settings)
    upgrade_database(settings.database_url)
    database = Database(settings.database_url)
    try:
        with database.engine.begin() as connection:
            reset_application_data(connection)
        with database.session() as session:
            users = create_e2e_users(session, settings)
            return session_payload(users, settings, utc_now())
    finally:
        database.dispose()


def load_settings() -> Settings:
    # _env_file=None: only the environment Playwright passes counts, never backend/.env.
    return Settings(_env_file=None)


def main() -> int:
    try:
        settings = load_settings()
        payload = prepare_e2e_database(settings)
    except ValidationError as error:
        fields = ", ".join(".".join(str(part) for part in item["loc"]) for item in error.errors())
        print(f"Invalid e2e settings: {fields}", file=sys.stderr)
        return EXIT_REFUSED
    except FixtureRefusedError as error:
        print(error, file=sys.stderr)
        return EXIT_REFUSED

    print(json.dumps(payload, indent=JSON_INDENT))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
