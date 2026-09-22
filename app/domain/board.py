"""Pure board rules: which columns exist, which statuses each shows, and the closed window."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from app.core.constants import BOARD_CLOSED_VISIBLE_DAYS
from app.domain.enums import TicketStatus


class BoardColumnId(StrEnum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


@dataclass(frozen=True)
class BoardColumn:
    """`recently_closed_only` limits the column to tickets closed within the visible window."""

    id: BoardColumnId
    name: str
    statuses: tuple[TicketStatus, ...]
    recently_closed_only: bool = False


# The Board section of the spec, in display order. Every status is on exactly one column.
BOARD_COLUMNS = (
    BoardColumn(
        id=BoardColumnId.TODO,
        name="To Do",
        statuses=(TicketStatus.OPEN, TicketStatus.REOPENED),
    ),
    BoardColumn(
        id=BoardColumnId.IN_PROGRESS,
        name="In Progress",
        statuses=(TicketStatus.IN_PROGRESS,),
    ),
    BoardColumn(
        id=BoardColumnId.RESOLVED,
        name="Resolved",
        statuses=(TicketStatus.RESOLVED,),
    ),
    BoardColumn(
        id=BoardColumnId.CLOSED,
        name="Closed",
        statuses=(TicketStatus.CLOSED,),
        recently_closed_only=True,
    ),
)

_COLUMNS_BY_STATUS = {status: column for column in BOARD_COLUMNS for status in column.statuses}


def column_for_status(status: TicketStatus) -> BoardColumn:
    return _COLUMNS_BY_STATUS[status]


def closed_visible_since(now: datetime) -> datetime:
    """Tickets closed at or after this moment still show on the Closed column."""
    return now - timedelta(days=BOARD_CLOSED_VISIBLE_DAYS)
