from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from app.models import Ticket, TicketAttachment


class AttachmentRepository:
    """Soft-deleted attachments, and attachments on soft-deleted tickets, are invisible here."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def add_all(self, attachments: Sequence[TicketAttachment]) -> None:
        """Attachments are written in the given order, which is also their list order."""
        self._session.add_all(attachments)
        self._session.flush()

    def get(self, attachment_id: UUID, *, for_update: bool = False) -> TicketAttachment | None:
        """`for_update` locks the attachment row and reloads it."""
        statement = (
            select(TicketAttachment)
            .join(Ticket, Ticket.id == TicketAttachment.ticket_id)
            .where(
                TicketAttachment.id == attachment_id,
                _not_deleted(),
                Ticket.deleted_at.is_(None),
            )
        )
        if for_update:
            statement = statement.with_for_update(of=TicketAttachment).execution_options(
                populate_existing=True
            )
        return self._session.scalar(statement)

    def list_for_ticket(self, ticket_id: UUID) -> list[TicketAttachment]:
        """Oldest first, with uploaders."""
        attachments = self._session.scalars(
            select(TicketAttachment)
            .where(TicketAttachment.ticket_id == ticket_id, _not_deleted())
            .order_by(TicketAttachment.created_at, TicketAttachment.id)
        ).all()
        return list(attachments)


def _not_deleted() -> ColumnElement[bool]:
    return TicketAttachment.deleted_at.is_(None)
