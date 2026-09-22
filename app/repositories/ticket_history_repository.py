from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import TicketHistory


class TicketHistoryRepository:
    """Append-only: entries are added and read, never changed."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, entries: Iterable[TicketHistory]) -> None:
        """Entries are written in the given order, which is also their read order."""
        self._session.add_all(list(entries))

    def list_for_ticket(
        self, ticket_id: UUID, *, offset: int, limit: int
    ) -> tuple[list[TicketHistory], int]:
        condition = TicketHistory.ticket_id == ticket_id
        total = self._session.scalar(
            select(func.count()).select_from(TicketHistory).where(condition)
        )
        entries = self._session.scalars(
            select(TicketHistory)
            .where(condition)
            .order_by(TicketHistory.created_at, TicketHistory.id)
            .offset(offset)
            .limit(limit)
        ).all()
        return list(entries), total or 0
