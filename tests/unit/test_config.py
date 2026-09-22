import pytest
from pydantic import ValidationError

from app.core.config import AppEnv, Settings

VALID_SECRET = "s" * 32


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "database_url": "postgresql+psycopg://raise:secret@localhost:5545/raise",
        "session_secret": VALID_SECRET,
        "google_client_id": "client-id",
        "tech_lead_email": "Lead@Optiminastic.com",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_rejects_short_session_secret() -> None:
    with pytest.raises(ValidationError):
        make_settings(session_secret="too-short")


def test_lowercases_tech_lead_email_and_domain() -> None:
    settings = make_settings(allowed_google_domain="Optiminastic.COM")

    assert settings.tech_lead_email == "lead@optiminastic.com"
    assert settings.allowed_google_domain == "optiminastic.com"


@pytest.mark.parametrize(
    ("app_env", "expected"),
    [(AppEnv.DEVELOPMENT, False), (AppEnv.TEST, False), (AppEnv.PRODUCTION, True)],
)
def test_cookie_secure_only_in_production(app_env: AppEnv, expected: bool) -> None:
    assert make_settings(app_env=app_env).cookie_secure is expected


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("postgres://u:p@host:5432/raise", "postgresql+psycopg://u:p@host:5432/raise"),
        ("postgresql://u:p@host:5432/raise", "postgresql+psycopg://u:p@host:5432/raise"),
        ("postgresql+psycopg://u:p@host:5432/raise", "postgresql+psycopg://u:p@host:5432/raise"),
        ("  postgresql://u:p@host/raise ", "postgresql+psycopg://u:p@host/raise"),
    ],
)
def test_database_url_uses_the_psycopg_driver(given: str, expected: str) -> None:
    assert make_settings(database_url=given).database_url == expected


def test_database_url_rejects_other_databases() -> None:
    with pytest.raises(ValidationError):
        make_settings(database_url="mysql://u:p@host/raise")
