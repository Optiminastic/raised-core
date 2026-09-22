from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, exists, func, select, update
from sqlalchemy.orm import Session

from app.domain.tickets import format_ticket_key
from app.models import Notification, Project, Ticket, TicketWatcher


@dataclass(frozen=True)
class NotificationEntry:
    """A notification with the ticket facts a list shows."""

    notification: Notification
    ticket_key: str
    ticket_title: str


class NotificationRepository:
    """Notifications about soft-deleted tickets are invisible to every read and update here."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, notifications: Sequence[Notification]) -> None:
        """Flushes, so the new ids are known inside the caller's transaction."""
        if not notifications:
            return
        self._session.add_all(notifications)
        self._session.flush()

    def list_for_recipient(
        self, recipient_id: UUID, *, unread_only: bool, offset: int, limit: int
    ) -> tuple[list[NotificationEntry], int]:
        """Newest first."""
        conditions = _recipient_conditions(recipient_id, unread_only=unread_only)
        total = self._session.scalar(
            select(func.count()).select_from(Notification).where(*conditions, _on_visible_ticket())
        )
        rows = self._session.execute(
            select(Notification, Project.key, Ticket.number, Ticket.title)
            .join(Ticket, Ticket.id == Notification.ticket_id)
            .join(Project, Project.id == Ticket.project_id)
            .where(*conditions, Ticket.deleted_at.is_(None))
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .offset(offset)
            .limit(limit)
        ).all()
        entries = [
            NotificationEntry(
                notification=notification,
                ticket_key=format_ticket_key(project_key, number),
                ticket_title=title,
            )
            for notification, project_key, number, title in rows
        ]
        return entries, total or 0

    def count_unread(self, recipient_id: UUID) -> int:
        conditions = _recipient_conditions(recipient_id, unread_only=True)
        total = self._session.scalar(
            select(func.count()).select_from(Notification).where(*conditions, _on_visible_ticket())
        )
        return total or 0

    def mark_read(self, notification_id: UUID, recipient_id: UUID, *, read_at: datetime) -> bool:
        """False when the recipient has no such visible notification. Keeps an earlier read_at."""
        row = self._session.execute(
            update(Notification)
            .where(
                Notification.id == notification_id,
                *_recipient_conditions(recipient_id, unread_only=False),
                _on_visible_ticket(),
            )
            .values(read_at=func.coalesce(Notification.read_at, read_at))
            .returning(Notification.id)
            .execution_options(synchronize_session="fetch")
        ).first()
        return row is not None

    def mark_all_read(self, recipient_id: UUID, *, read_at: datetime) -> None:
        self._session.execute(
            update(Notification)
            .where(
                Notification.recipient_id == recipient_id,
                Notification.read_at.is_(None),
            )
            .values(read_at=read_at)
            .execution_options(synchronize_session="fetch")
        )

    def watcher_ids(self, ticket_id: UUID) -> tuple[UUID, ...]:
        """Watchers in the order they started watching."""
        ids = self._session.scalars(
            select(TicketWatcher.user_id)
            .where(TicketWatcher.ticket_id == ticket_id)
            .order_by(TicketWatcher.created_at, TicketWatcher.user_id)
        ).all()
        return tuple(ids)


def _recipient_conditions(recipient_id: UUID, *, unread_only: bool) -> list[ColumnElement[bool]]:
    conditions = [Notification.recipient_id == recipient_id]
    if unread_only:
        conditions.append(Notification.read_at.is_(None))
    return conditions


def _on_visible_ticket() -> ColumnElement[bool]:
    """For statements that do not join tickets themselves."""
    return exists().where(Ticket.id == Notification.ticket_id, Ticket.deleted_at.is_(None))
