from app.integrations.email.base import OutgoingEmail
from app.integrations.email.errors import EmailDeliveryError


class RecordingEmailSender:
    """In-memory `EmailSender` for tests. Set `unavailable` to simulate an SMTP outage."""

    def __init__(self, *, unavailable: bool = False) -> None:
        self.unavailable = unavailable
        self.sent: list[OutgoingEmail] = []

    def send(self, message: OutgoingEmail) -> None:
        if self.unavailable:
            raise EmailDeliveryError()
        self.sent.append(message)
