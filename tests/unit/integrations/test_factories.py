from pydantic import SecretStr

from app.core.config import SmtpSecurity
from app.integrations.email.factory import build_email_sender
from app.integrations.email.smtp import SmtpEmailSender
from app.integrations.storage.factory import build_file_storage
from app.integrations.storage.s3 import S3FileStorage
from tests.unit.integrations.support import (
    LOCAL_EMAIL_SETTINGS,
    LOCAL_STORAGE_SETTINGS,
    SettingsFactory,
)


def test_no_file_storage_without_settings(make_settings: SettingsFactory) -> None:
    assert build_file_storage(make_settings()) is None


def test_builds_s3_storage_from_settings(make_settings: SettingsFactory) -> None:
    storage = build_file_storage(make_settings(**LOCAL_STORAGE_SETTINGS))

    assert isinstance(storage, S3FileStorage)
    assert storage.bucket == "raise-attachments"


def test_no_email_sender_without_settings(make_settings: SettingsFactory) -> None:
    assert build_email_sender(make_settings()) is None


def test_builds_smtp_sender_from_settings(make_settings: SettingsFactory) -> None:
    sender = build_email_sender(
        make_settings(
            smtp_host="smtp.gmail.com",
            smtp_port=465,
            smtp_security="ssl",
            smtp_username="raise@optiminastic.com",
            smtp_password="app-password",
            email_from="Raise <raise@optiminastic.com>",
        )
    )

    assert isinstance(sender, SmtpEmailSender)
    assert sender.host == "smtp.gmail.com"
    assert sender.port == 465
    assert sender.security is SmtpSecurity.SSL
    assert sender.sender == "Raise <raise@optiminastic.com>"
    assert sender.username == "raise@optiminastic.com"
    assert sender.password == SecretStr("app-password")


def test_builds_local_smtp_sender_without_credentials(make_settings: SettingsFactory) -> None:
    sender = build_email_sender(make_settings(**LOCAL_EMAIL_SETTINGS))

    assert isinstance(sender, SmtpEmailSender)
    assert sender.security is SmtpSecurity.NONE
    assert sender.username is None
