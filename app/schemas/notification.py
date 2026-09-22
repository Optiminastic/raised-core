from typing import Self
from uuid import UUID

from pydantic import BaseModel

from app.domain.enums import NotificationKind
from app.repositories.notification_repository import NotificationEntry
from app.schemas.common import UtcDateTime
from app.schemas.user import UserSummaryOut


class NotificationTicketOut(BaseModel):
    key: str
    title: str


class NotificationOut(BaseModel):
    """A null actor means the system acted."""

    id: UUID
    kind: NotificationKind
    ticket: NotificationTicketOut
    actor: UserSummaryOut | None
    created_at: UtcDateTime
    read_at: UtcDateTime | None

    @classmethod
    def from_entry(cls, entry: NotificationEntry) -> Self:
        notification = entry.notification
        actor = notification.actor
        return cls(
            id=notification.id,
            kind=notification.kind,
            ticket=NotificationTicketOut(key=entry.ticket_key, title=entry.ticket_title),
            actor=None if actor is None else UserSummaryOut.model_validate(actor),
            created_at=notification.created_at,
            read_at=notification.read_at,
        )


class UnreadCountOut(BaseModel):
    count: int
