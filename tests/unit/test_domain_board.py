"""Board columns: fixed order, every status on exactly one column, and the closed window."""

from datetime import UTC, datetime, timedelta

import pytest

from app.core.constants import BOARD_CLOSED_VISIBLE_DAYS
from app.domain.board import (
    BOARD_COLUMNS,
    BoardColumnId,
    closed_visible_since,
    column_for_status,
)
from app.domain.enums import TicketStatus

NOW = datetime(2026, 9, 17, 9, 30, tzinfo=UTC)
S = TicketStatus


def test_columns_are_todo_in_progress_resolved_closed_in_that_order() -> None:
    assert [(column.id, column.name, column.statuses) for column in BOARD_COLUMNS] == [
        (BoardColumnId.TODO, "To Do", (S.OPEN, S.REOPENED)),
        (BoardColumnId.IN_PROGRESS, "In Progress", (S.IN_PROGRESS,)),
        (BoardColumnId.RESOLVED, "Resolved", (S.RESOLVED,)),
        (BoardColumnId.CLOSED, "Closed", (S.CLOSED,)),
    ]


def test_column_ids_are_the_contract_values() -> None:
    assert [column.id.value for column in BOARD_COLUMNS] == [
        "todo",
        "in_progress",
        "resolved",
        "closed",
    ]


def test_every_status_is_on_exactly_one_column() -> None:
    placed = [status for column in BOARD_COLUMNS for status in column.statuses]

    assert sorted(placed) == sorted(TicketStatus)


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (S.OPEN, BoardColumnId.TODO),
        (S.REOPENED, BoardColumnId.TODO),
        (S.IN_PROGRESS, BoardColumnId.IN_PROGRESS),
        (S.RESOLVED, BoardColumnId.RESOLVED),
        (S.CLOSED, BoardColumnId.CLOSED),
    ],
)
def test_column_for_status(status: TicketStatus, expected: BoardColumnId) -> None:
    assert column_for_status(status).id == expected


def test_only_the_closed_column_is_limited_to_recently_closed_tickets() -> None:
    limited = [column.id for column in BOARD_COLUMNS if column.recently_closed_only]

    assert limited == [BoardColumnId.CLOSED]


def test_closed_tickets_stay_visible_for_the_configured_number_of_days() -> None:
    assert BOARD_CLOSED_VISIBLE_DAYS == 14
    assert closed_visible_since(NOW) == NOW - timedelta(days=BOARD_CLOSED_VISIBLE_DAYS)
