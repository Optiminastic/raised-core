"""Board service behavior the HTTP tests cannot reach: query counts and the exact closed window."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.core.constants import BOARD_CLOSED_VISIBLE_DAYS
from app.domain.board import BoardColumnId
from app.domain.enums import TicketStatus
from app.services.board_service import BoardService
from tests.support.factories import create_project, create_ticket, create_user
from tests.support.queries import recorded_selects

NOW = datetime(2026, 9, 17, 9, 30, tzinfo=UTC)
VISIBLE_SINCE = NOW - timedelta(days=BOARD_CLOSED_VISIBLE_DAYS)
ONE_MICROSECOND = timedelta(microseconds=1)
BOARD_STATUSES = (
    TicketStatus.OPEN,
    TicketStatus.REOPENED,
    TicketStatus.IN_PROGRESS,
    TicketStatus.RESOLVED,
    TicketStatus.CLOSED,
)


def fixed_clock() -> datetime:
    return NOW


@pytest.mark.parametrize("tickets_per_status", [1, 3])
def test_board_uses_a_fixed_number_of_queries(db_session: Session, tickets_per_status: int) -> None:
    project = create_project(db_session, lead=create_user(db_session))
    for status in BOARD_STATUSES:
        for _ in range(tickets_per_status):
            create_ticket(
                db_session,
                project=project,
                status=status,
                reporter=create_user(db_session),
                assignee=create_user(db_session),
            )
    viewer = create_user(db_session)
    key = project.key
    db_session.expunge_all()

    with recorded_selects(db_session) as statements:
        board = BoardService(db_session).get_board(actor=viewer, key=key, assignee=None)
        cards = [
            (card.ticket.key, card.ticket.assignee.email, card.transitions)
            for column in board.columns
            for card in column.cards
        ]

    assert len(cards) == len(BOARD_STATUSES) * tickets_per_status
    # the project with its lead, then every column's cards with their people and totals
    assert len(statements) == 2


def test_closed_column_includes_tickets_closed_exactly_at_the_window_start(
    db_session: Session,
) -> None:
    lead = create_user(db_session)
    project = create_project(db_session, lead=lead)
    closed_at = {
        "inside": NOW - timedelta(days=1),
        "at_window_start": VISIBLE_SINCE,
        "just_before_window": VISIBLE_SINCE - ONE_MICROSECOND,
    }
    keys = {}
    for label, moment in closed_at.items():
        ticket = create_ticket(db_session, project=project, status=TicketStatus.CLOSED)
        ticket.closed_at = moment
        db_session.commit()
        keys[label] = ticket.key

    board = BoardService(db_session, clock=fixed_clock).get_board(
        actor=lead, key=project.key, assignee=None
    )

    closed = next(item for item in board.columns if item.column.id == BoardColumnId.CLOSED)
    assert sorted(card.ticket.key for card in closed.cards) == sorted(
        [keys["inside"], keys["at_window_start"]]
    )
    assert closed.total == 2
