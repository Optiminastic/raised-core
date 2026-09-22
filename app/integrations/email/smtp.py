"""SMTP `EmailSender` on the standard library (Google Workspace in production, Mailpit locally)."""

import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr

from pydantic import SecretStr

from app.core.config import SmtpSecurity
from app.integrations.email.base import OutgoingEmail
from app.integrations.email.constants import MESSAGE_ID_FALLBACK_DOMAIN, SMTP_TIMEOUT_SECONDS
from app.integrations.email.errors import EmailDeliveryError

HTML_SUBTYPE = "html"


@dataclass(frozen=True, kw_only=True)
class SmtpEmailSender:
    host: str
    port: int
    security: SmtpSecurity
    sender: str
    username: str | None = None
    password: SecretStr | None = None
    timeout_seconds: float = SMTP_TIMEOUT_SECONDS

    def __post_init__(self) -> None:
        has_credentials = self.username is not None or self.password is not None
        if has_credentials and self.security is SmtpSecurity.NONE:
            raise ValueError("SMTP credentials require starttls or ssl security")

    def send(self, message: OutgoingEmail) -> None:
        try:
            mime_message = self._build_message(message)
            with self._connect() as connection:
                if self.security is SmtpSecurity.STARTTLS:
                    connection.starttls(context=ssl.create_default_context())
                if self.username is not None and self.password is not None:
                    connection.login(self.username, self.password.get_secret_value())
                connection.send_message(mime_message)
        # smtplib and ssl errors are OSErrors; header validation raises ValueError.
        except (OSError, ValueError) as exc:
            raise EmailDeliveryError() from exc

    def _connect(self) -> smtplib.SMTP:
        if self.security is SmtpSecurity.SSL:
            return smtplib.SMTP_SSL(
                self.host,
                self.port,
                timeout=self.timeout_seconds,
                context=ssl.create_default_context(),
            )
        return smtplib.SMTP(self.host, self.port, timeout=self.timeout_seconds)

    def _build_message(self, message: OutgoingEmail) -> EmailMessage:
        mime_message = EmailMessage()
        mime_message["From"] = self.sender
        mime_message["To"] = message.to
        mime_message["Subject"] = message.subject
        mime_message["Date"] = formatdate(usegmt=True)
        mime_message["Message-ID"] = make_msgid(domain=self._sender_domain())
        mime_message.set_content(message.text_body)
        if message.html_body is not None:
            mime_message.add_alternative(message.html_body, subtype=HTML_SUBTYPE)
        return mime_message

    def _sender_domain(self) -> str:
        return parseaddr(self.sender)[1].rpartition("@")[2] or MESSAGE_ID_FALLBACK_DOMAIN
