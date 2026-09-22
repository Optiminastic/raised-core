from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import TicketWatcher


class TicketWatcherRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, pairs: Iterable[tuple[UUID, UUID]]) -> None:
        """Watch (ticket id, user id) pairs in one statement; existing watchers are kept."""
        rows = [{"ticket_id": ticket_id, "user_id": user_id} for ticket_id, user_id in pairs]
        if not rows:
            return
        self._session.execute(insert(TicketWatcher).values(rows).on_conflict_do_nothing())

    def remove(self, ticket_id: UUID, user_id: UUID) -> None:
        self._session.execute(
            delete(TicketWatcher).where(
                TicketWatcher.ticket_id == ticket_id, TicketWatcher.user_id == user_id
            )
        )
