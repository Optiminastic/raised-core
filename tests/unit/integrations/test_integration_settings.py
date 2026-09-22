import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import SmtpSecurity
from tests.unit.integrations.support import (
    LOCAL_EMAIL_SETTINGS,
    LOCAL_STORAGE_SETTINGS,
    SettingsFactory,
)


def test_integrations_are_optional_and_off_by_default(make_settings: SettingsFactory) -> None:
    settings = make_settings()

    assert settings.s3_endpoint_url is None
    assert settings.s3_bucket is None
    assert settings.s3_region is None
    assert settings.s3_access_key_id is None
    assert settings.s3_secret_access_key is None
    assert settings.smtp_host is None
    assert settings.smtp_port == 587
    assert settings.smtp_username is None
    assert settings.smtp_password is None
    assert settings.smtp_security is SmtpSecurity.STARTTLS
    assert settings.email_from is None
    assert settings.storage_configured is False
    assert settings.email_configured is False


def test_storage_is_configured_with_bucket_region_and_credentials(
    make_settings: SettingsFactory,
) -> None:
    settings = make_settings(**LOCAL_STORAGE_SETTINGS)

    assert settings.storage_configured is True
    assert isinstance(settings.s3_access_key_id, SecretStr)
    assert isinstance(settings.s3_secret_access_key, SecretStr)
    assert "test-secret-key" not in repr(settings)


def test_storage_endpoint_is_optional_for_aws(make_settings: SettingsFactory) -> None:
    settings = make_settings(**{**LOCAL_STORAGE_SETTINGS, "s3_endpoint_url": None})

    assert settings.storage_configured is True


@pytest.mark.parametrize(
    ("missing_field", "env_name"),
    [
        ("s3_bucket", "S3_BUCKET"),
        ("s3_region", "S3_REGION"),
        ("s3_access_key_id", "S3_ACCESS_KEY_ID"),
        ("s3_secret_access_key", "S3_SECRET_ACCESS_KEY"),
    ],
)
def test_partial_storage_settings_are_rejected(
    make_settings: SettingsFactory, missing_field: str, env_name: str
) -> None:
    with pytest.raises(ValidationError, match=env_name):
        make_settings(**{**LOCAL_STORAGE_SETTINGS, missing_field: None})


def test_email_is_configured_with_host_and_sender(make_settings: SettingsFactory) -> None:
    settings = make_settings(**LOCAL_EMAIL_SETTINGS)

    assert settings.email_configured is True
    assert settings.smtp_port == 1025
    assert settings.smtp_security is SmtpSecurity.NONE


@pytest.mark.parametrize(
    ("missing_field", "env_name"), [("smtp_host", "SMTP_HOST"), ("email_from", "EMAIL_FROM")]
)
def test_partial_email_settings_are_rejected(
    make_settings: SettingsFactory, missing_field: str, env_name: str
) -> None:
    with pytest.raises(ValidationError, match=env_name):
        make_settings(**{**LOCAL_EMAIL_SETTINGS, missing_field: None})


@pytest.mark.parametrize(
    ("credentials", "env_name"),
    [({"smtp_username": "sender"}, "SMTP_PASSWORD"), ({"smtp_password": "pw"}, "SMTP_USERNAME")],
)
def test_smtp_username_and_password_come_together(
    make_settings: SettingsFactory, credentials: dict[str, object], env_name: str
) -> None:
    with pytest.raises(ValidationError, match=env_name):
        make_settings(**LOCAL_EMAIL_SETTINGS, **credentials)


def test_blank_values_count_as_unset(make_settings: SettingsFactory) -> None:
    blank = dict.fromkeys(LOCAL_STORAGE_SETTINGS, "") | {
        "smtp_host": " ",
        "smtp_username": "",
        "smtp_password": "",
        "email_from": "",
    }

    settings = make_settings(**blank)

    assert settings.s3_bucket is None
    assert settings.s3_access_key_id is None
    assert settings.smtp_host is None
    assert settings.smtp_password is None
    assert settings.storage_configured is False
    assert settings.email_configured is False


def test_settings_read_integration_values_from_environment(
    make_settings: SettingsFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setenv("SMTP_SECURITY", "ssl")
    monkeypatch.setenv("EMAIL_FROM", "raise@optiminastic.com")

    settings = make_settings()

    assert settings.smtp_port == 465
    assert settings.smtp_security is SmtpSecurity.SSL
    assert settings.email_configured is True


@pytest.mark.parametrize("overrides", [{"smtp_security": "tls"}, {"smtp_port": 0}])
def test_rejects_invalid_smtp_transport_values(
    make_settings: SettingsFactory, overrides: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        make_settings(**LOCAL_EMAIL_SETTINGS | overrides)
