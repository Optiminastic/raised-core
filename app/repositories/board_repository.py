"""Board queries: the top cards of every column and each column's full count in one statement."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, and_, case, func, or_, select
from sqlalchemy.orm import Session, aliased, defer, lazyload, raiseload

from app.domain.board import BOARD_COLUMNS, BoardColumn
from app.domain.enums import TicketSort
from app.models import Ticket
from app.repositories.ticket_repository import SORT_EXPRESSIONS

POSITION_LABEL = "board_position"
COLUMN_TOTAL_LABEL = "board_column_total"


@dataclass(frozen=True)
class BoardQuery:
    """`assignee_id` None means every assignee."""

    project_id: UUID
    closed_visible_since: datetime
    column_limit: int
    assignee_id: UUID | None = None


@dataclass(frozen=True)
class BoardTicket:
    """A ticket on the board with the full count of its column under the same filters."""

    ticket: Ticket
    column_total: int


class BoardRepository:
    """Soft-deleted tickets never appear on the board."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def list_cards(self, query: BoardQuery) -> list[BoardTicket]:
        """Cards in board order within each column, with their assignees loaded.

        Cards skip what the board never shows: the description and the reporter raise if read.
        The project is read from the session, where looking up the board's project put it.
        """
        column = _column_expression()
        ranked = (
            select(
                Ticket,
                func.row_number()
                .over(partition_by=column, order_by=_card_ordering())
                .label(POSITION_LABEL),
                func.count().over(partition_by=column).label(COLUMN_TOTAL_LABEL),
            )
            .where(*_visible_conditions(query))
            .subquery()
        )
        card = aliased(Ticket, ranked)
        position = ranked.c[POSITION_LABEL]
        rows = self._session.execute(
            select(card, ranked.c[COLUMN_TOTAL_LABEL])
            .options(
                defer(card.description, raiseload=True),
                raiseload(card.reporter),
                lazyload(card.project),
            )
            .where(position <= query.column_limit)
            .order_by(position)
        ).all()
        return [BoardTicket(ticket=row[0], column_total=row[1]) for row in rows]


def _column_expression() -> ColumnElement[str]:
    """The id of the column that shows a ticket's status."""
    return case(
        {status: column.id.value for column in BOARD_COLUMNS for status in column.statuses},
        value=Ticket.status,
    )


def _card_ordering() -> list[ColumnElement[object]]:
    """Urgent first, then the most recently updated, then a stable tie-breaker."""
    return [SORT_EXPRESSIONS[TicketSort.PRIORITY], Ticket.updated_at.desc(), Ticket.id]


def _visible_conditions(query: BoardQuery) -> list[ColumnElement[bool]]:
    conditions = [
        Ticket.project_id == query.project_id,
        Ticket.deleted_at.is_(None),
        or_(*(_column_condition(column, query) for column in BOARD_COLUMNS)),
    ]
    if query.assignee_id is not None:
        conditions.append(Ticket.assignee_id == query.assignee_id)
    return conditions


def _column_condition(column: BoardColumn, query: BoardQuery) -> ColumnElement[bool]:
    in_column = Ticket.status.in_(column.statuses)
    if not column.recently_closed_only:
        return in_column
    return and_(in_column, Ticket.closed_at >= query.closed_visible_since)
