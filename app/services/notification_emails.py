"""Notification emails of one unit of work, sent only after its transaction commits.

1. While the transaction is open, `NotificationService` queues a rendered email per notification.
2. The session's commit releases the queued emails; a rollback discards them.
3. After the response, a FastAPI background task calls `deliver_committed_emails`, which sends
   each email through `send_quietly`: failures are logged with the notification id and never
   reach the request.

When SMTP is not configured no `NotificationEmails` exists, so nothing is rendered or sent.
"""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import event
from sqlalchemy.orm import Session, SessionTransaction

from app.core.logging import get_logger
from app.integrations.email.base import EmailSender, OutgoingEmail
from app.integrations.email.delivery import send_quietly
from app.integrations.email.templates import TicketEmailKind, render_ticket_email
from app.models import Notification

TICKET_PATH_PREFIX = "/tickets/"
NOTIFICATION_REFERENCE = "notification {id}"

logger = get_logger("notifications.email")


@dataclass(frozen=True)
class QueuedEmail:
    notification_id: UUID
    message: OutgoingEmail


def ticket_url(frontend_origin: str, ticket_key: str) -> str:
    """The ticket page in the web app: `{FRONTEND_ORIGIN}/tickets/{key}`."""
    return f"{frontend_origin.rstrip('/')}{TICKET_PATH_PREFIX}{ticket_key}"


class NotificationEmails:
    def __init__(self, session: Session, *, frontend_origin: str) -> None:
        self._frontend_origin = frontend_origin
        self._pending: list[QueuedEmail] = []
        self._committed: list[QueuedEmail] = []
        event.listen(session, "after_commit", self._release_pending)
        event.listen(session, "after_soft_rollback", self._discard_pending)

    def queue(
        self,
        notification: Notification,
        *,
        to: str,
        ticket_key: str,
        ticket_title: str,
        actor_name: str | None,
    ) -> None:
        """Renders now, while the data is loaded; a rendering problem is logged, never raised."""
        reference = NOTIFICATION_REFERENCE.format(id=notification.id)
        try:
            message = render_ticket_email(
                TicketEmailKind(notification.kind),
                to=to,
                ticket_key=ticket_key,
                ticket_title=ticket_title,
                actor_name=actor_name,
                ticket_url=ticket_url(self._frontend_origin, ticket_key),
            )
        except ValueError:
            logger.error("Email for %s was not queued: it could not be rendered", reference)
            return
        self._pending.append(QueuedEmail(notification_id=notification.id, message=message))

    def take_committed(self) -> list[QueuedEmail]:
        committed, self._committed = self._committed, []
        return committed

    def _release_pending(self, _session: Session) -> None:
        self._committed.extend(self._pending)
        self._pending.clear()

    def _discard_pending(self, _session: Session, previous_transaction: SessionTransaction) -> None:
        if previous_transaction.parent is None:
            self._pending.clear()


def deliver_committed_emails(emails: NotificationEmails, sender: EmailSender) -> None:
    """Background task. Never raises: `send_quietly` logs each failure with its reference."""
    for queued in emails.take_committed():
        send_quietly(
            sender,
            queued.message,
            logger=logger,
            reference=NOTIFICATION_REFERENCE.format(id=queued.notification_id),
        )
