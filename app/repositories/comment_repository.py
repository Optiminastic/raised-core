from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Ticket, TicketComment


class CommentRepository:
    """Soft-deleted comments, and comments on soft-deleted tickets, are invisible here."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, comment: TicketComment) -> None:
        self._session.add(comment)
        self._session.flush()

    def get(self, comment_id: UUID, *, for_update: bool = False) -> TicketComment | None:
        """`for_update` locks the comment row and reloads it."""
        statement = (
            select(TicketComment)
            .join(Ticket, Ticket.id == TicketComment.ticket_id)
            .where(
                TicketComment.id == comment_id,
                TicketComment.deleted_at.is_(None),
                Ticket.deleted_at.is_(None),
            )
        )
        if for_update:
            statement = statement.with_for_update(of=TicketComment).execution_options(
                populate_existing=True
            )
        return self._session.scalar(statement)

    def list_for_ticket(
        self, ticket_id: UUID, *, offset: int, limit: int
    ) -> tuple[list[TicketComment], int]:
        conditions = [TicketComment.ticket_id == ticket_id, TicketComment.deleted_at.is_(None)]
        total = self._session.scalar(
            select(func.count()).select_from(TicketComment).where(*conditions)
        )
        comments = self._session.scalars(
            select(TicketComment)
            .where(*conditions)
            .order_by(TicketComment.created_at, TicketComment.id)
            .offset(offset)
            .limit(limit)
        ).all()
        return list(comments), total or 0
