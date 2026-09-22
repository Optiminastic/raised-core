import smtplib
import ssl
from email.message import EmailMessage
from typing import Self

import pytest
from pydantic import SecretStr

from app.core.config import SmtpSecurity
from app.integrations.email import smtp as smtp_module
from app.integrations.email.base import OutgoingEmail
from app.integrations.email.constants import SMTP_TIMEOUT_SECONDS
from app.integrations.email.errors import EmailDeliveryError
from app.integrations.email.smtp import SmtpEmailSender

RECIPIENT = "dev.one@optiminastic.com"
SENDER = "Raise <raise@optiminastic.com>"
MESSAGE = OutgoingEmail(
    to=RECIPIENT,
    subject="Dev Two assigned you AVR-42: Fix login",
    text_body="Plain text body",
    html_body="<p>HTML body</p>",
)


class FakeSmtp:
    """Records what the sender does with an SMTP connection."""

    connections: list["FakeSmtp"] = []
    fail_on: str | None = None
    failure: Exception = smtplib.SMTPServerDisconnected("connection lost")

    def __init__(
        self,
        host: str,
        port: int,
        *,
        timeout: float,
        context: ssl.SSLContext | None = None,
    ) -> None:
        self._maybe_fail("connect")
        self.host = host
        self.port = port
        self.timeout = timeout
        self.context = context
        self.calls: list[str] = []
        self.starttls_context: ssl.SSLContext | None = None
        self.login_arguments: tuple[str, str] | None = None
        self.sent: list[EmailMessage] = []
        self.closed = False
        FakeSmtp.connections.append(self)

    def _maybe_fail(self, step: str) -> None:
        if FakeSmtp.fail_on == step:
            raise FakeSmtp.failure

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.closed = True

    def starttls(self, *, context: ssl.SSLContext) -> None:
        self._maybe_fail("starttls")
        self.calls.append("starttls")
        self.starttls_context = context

    def login(self, user: str, password: str) -> None:
        self._maybe_fail("login")
        self.calls.append("login")
        self.login_arguments = (user, password)

    def send_message(self, message: EmailMessage) -> None:
        self._maybe_fail("send")
        self.calls.append("send_message")
        self.sent.append(message)


class FakeSmtpSsl(FakeSmtp):
    pass


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeSmtp.connections = []
    FakeSmtp.fail_on = None
    FakeSmtp.failure = smtplib.SMTPServerDisconnected("connection lost")
    monkeypatch.setattr(smtp_module.smtplib, "SMTP", FakeSmtp)
    monkeypatch.setattr(smtp_module.smtplib, "SMTP_SSL", FakeSmtpSsl)


def make_sender(**overrides: object) -> SmtpEmailSender:
    values: dict[str, object] = {
        "host": "smtp.gmail.com",
        "port": 587,
        "security": SmtpSecurity.STARTTLS,
        "sender": SENDER,
        "username": "raise@optiminastic.com",
        "password": SecretStr("app-password"),
    }
    values.update(overrides)
    return SmtpEmailSender(**values)  # type: ignore[arg-type]


def only_connection() -> FakeSmtp:
    assert len(FakeSmtp.connections) == 1
    return FakeSmtp.connections[0]


def test_starttls_then_login_then_send() -> None:
    make_sender().send(MESSAGE)

    connection = only_connection()
    assert type(connection) is FakeSmtp
    assert (connection.host, connection.port) == ("smtp.gmail.com", 587)
    assert connection.timeout == SMTP_TIMEOUT_SECONDS
    assert connection.calls == ["starttls", "login", "send_message"]
    assert connection.login_arguments == ("raise@optiminastic.com", "app-password")
    assert connection.closed is True


def test_starttls_verifies_the_server_certificate() -> None:
    make_sender().send(MESSAGE)

    context = only_connection().starttls_context
    assert isinstance(context, ssl.SSLContext)
    assert context.check_hostname is True
    assert context.verify_mode == ssl.CERT_REQUIRED


def test_implicit_tls_uses_smtp_ssl_without_starttls() -> None:
    make_sender(port=465, security=SmtpSecurity.SSL).send(MESSAGE)

    connection = only_connection()
    assert type(connection) is FakeSmtpSsl
    assert isinstance(connection.context, ssl.SSLContext)
    assert connection.context.check_hostname is True
    assert connection.calls == ["login", "send_message"]


def test_no_login_without_credentials() -> None:
    make_sender(
        host="localhost", port=1025, security=SmtpSecurity.NONE, username=None, password=None
    ).send(MESSAGE)

    connection = only_connection()
    assert type(connection) is FakeSmtp
    assert connection.calls == ["send_message"]


def test_refuses_to_send_credentials_without_encryption() -> None:
    with pytest.raises(ValueError, match="starttls or ssl"):
        make_sender(security=SmtpSecurity.NONE)


def test_builds_a_multipart_message_with_headers() -> None:
    make_sender().send(MESSAGE)

    message = only_connection().sent[0]
    assert message["From"] == SENDER
    assert message["To"] == RECIPIENT
    assert message["Subject"] == MESSAGE.subject
    assert message["Date"]
    assert message["Message-ID"].endswith("@optiminastic.com>")
    assert message.get_content_type() == "multipart/alternative"
    parts = {part.get_content_type(): part.get_content() for part in message.iter_parts()}
    assert parts["text/plain"].strip() == "Plain text body"
    assert parts["text/html"].strip() == "<p>HTML body</p>"


def test_text_only_message() -> None:
    make_sender().send(OutgoingEmail(to=RECIPIENT, subject="Hello", text_body="Only text"))

    message = only_connection().sent[0]
    assert message.get_content_type() == "text/plain"
    assert message.get_content().strip() == "Only text"


@pytest.mark.parametrize(
    ("step", "failure"),
    [
        ("connect", ConnectionRefusedError("refused")),
        ("connect", TimeoutError("timed out")),
        ("starttls", smtplib.SMTPNotSupportedError("STARTTLS extension not supported")),
        ("starttls", ssl.SSLCertVerificationError("certificate verify failed")),
        ("login", smtplib.SMTPAuthenticationError(535, b"Bad credentials")),
        ("send", smtplib.SMTPRecipientsRefused({RECIPIENT: (550, b"No such user")})),
        ("send", smtplib.SMTPServerDisconnected("connection lost")),
    ],
)
def test_delivery_failures_raise_email_delivery_error(step: str, failure: Exception) -> None:
    FakeSmtp.fail_on = step
    FakeSmtp.failure = failure

    with pytest.raises(EmailDeliveryError) as raised:
        make_sender().send(MESSAGE)

    assert raised.value.__cause__ is failure
    assert RECIPIENT not in str(raised.value)


def test_header_injection_is_a_delivery_error() -> None:
    hostile = OutgoingEmail(to=RECIPIENT, subject="Hi\r\nBcc: victim@example.com", text_body="x")

    with pytest.raises(EmailDeliveryError):
        make_sender().send(hostile)

    assert FakeSmtp.connections == []
