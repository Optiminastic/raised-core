from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class OutgoingEmail:
    # Hidden from repr so an address or ticket title never leaks into logs or tracebacks.
    to: str = field(repr=False)
    subject: str = field(repr=False)
    text_body: str = field(repr=False)
    html_body: str | None = field(default=None, repr=False)


class EmailSender(Protocol):
    def send(self, message: OutgoingEmail) -> None:
        """Deliver one message. Raises `EmailDeliveryError` on failure."""
        ...
