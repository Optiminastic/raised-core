from typing import cast

from app.core.config import Settings
from app.integrations.email.base import EmailSender
from app.integrations.email.smtp import SmtpEmailSender


def build_email_sender(settings: Settings) -> EmailSender | None:
    """The configured sender, or None when SMTP settings are not set."""
    if not settings.email_configured:
        return None
    # email_configured guarantees the host and sender are set.
    return SmtpEmailSender(
        host=cast(str, settings.smtp_host),
        port=settings.smtp_port,
        security=settings.smtp_security,
        sender=cast(str, settings.email_from),
        username=settings.smtp_username,
        password=settings.smtp_password,
    )
