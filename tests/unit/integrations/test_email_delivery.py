import logging

import pytest

from app.integrations.email.base import OutgoingEmail
from app.integrations.email.delivery import send_quietly
from app.integrations.email.errors import EmailDeliveryError
from app.integrations.email.recording import RecordingEmailSender

RECIPIENT = "dev.one@optiminastic.com"
SUBJECT = "Dev Two mentioned you on AVR-42: Secret project"
REFERENCE = "notification 3f2b7c1e-9d4a-4b8e-a1c2-5d6e7f8a9b0c"
MESSAGE = OutgoingEmail(to=RECIPIENT, subject=SUBJECT, text_body="Body text", html_body="<p>x</p>")
LOGGER = logging.getLogger("raise.tests.email")


class ExplodingSender:
    def send(self, message: OutgoingEmail) -> None:
        raise RuntimeError(f"unexpected failure for {message.to}")


def assert_private(caplog: pytest.LogCaptureFixture) -> None:
    assert RECIPIENT not in caplog.text
    assert "Secret project" not in caplog.text
    assert "Body text" not in caplog.text


def test_recording_sender_keeps_sent_messages() -> None:
    sender = RecordingEmailSender()

    sender.send(MESSAGE)

    assert sender.sent == [MESSAGE]


def test_unavailable_recording_sender_raises_delivery_error() -> None:
    sender = RecordingEmailSender(unavailable=True)

    with pytest.raises(EmailDeliveryError):
        sender.send(MESSAGE)

    assert sender.sent == []


def test_send_quietly_returns_true_and_logs_only_the_reference(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sender = RecordingEmailSender()

    with caplog.at_level(logging.INFO, logger=LOGGER.name):
        delivered = send_quietly(sender, MESSAGE, logger=LOGGER, reference=REFERENCE)

    assert delivered is True
    assert sender.sent == [MESSAGE]
    assert REFERENCE in caplog.text
    assert_private(caplog)


def test_send_quietly_swallows_delivery_errors(caplog: pytest.LogCaptureFixture) -> None:
    sender = RecordingEmailSender(unavailable=True)

    with caplog.at_level(logging.INFO, logger=LOGGER.name):
        delivered = send_quietly(sender, MESSAGE, logger=LOGGER, reference=REFERENCE)

    assert delivered is False
    [record] = [item for item in caplog.records if item.levelno == logging.WARNING]
    assert REFERENCE in record.getMessage()
    assert "EmailDeliveryError" in record.getMessage()
    assert record.exc_info is None
    assert_private(caplog)


def test_send_quietly_swallows_unexpected_errors_without_their_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger=LOGGER.name):
        delivered = send_quietly(ExplodingSender(), MESSAGE, logger=LOGGER, reference=REFERENCE)

    assert delivered is False
    [record] = [item for item in caplog.records if item.levelno == logging.ERROR]
    assert REFERENCE in record.getMessage()
    assert "RuntimeError" in record.getMessage()
    assert record.exc_info is None
    assert_private(caplog)
