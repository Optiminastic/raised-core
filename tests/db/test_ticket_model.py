from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.enums import (
    HistoryField,
    TicketPriority,
    TicketResolution,
    TicketStatus,
    TicketType,
)
from app.models import Ticket, TicketComment, TicketHistory, TicketWatcher
from tests.support.factories import create_project, create_ticket, create_user


def new_ticket(session: Session, **overrides: object) -> Ticket:
    lead = create_user(session)
    project = create_project(session, lead=lead)
    values: dict[str, object] = {
        "project": project,
        "number": 1,
        "title": "Crash",
        "type": TicketType.BUG,
        "reporter": lead,
        "assignee": lead,
        **overrides,
    }
    return Ticket(**values)


def test_ticket_round_trips_defaults_and_utc_timestamps(db_session: Session) -> None:
    ticket = new_ticket(db_session)
    db_session.add(ticket)
    db_session.commit()
    db_session.expire_all()

    loaded = db_session.get(Ticket, ticket.id)

    assert loaded is not None
    assert loaded.description == ""
    assert loaded.priority is TicketPriority.MEDIUM
    assert loaded.status is TicketStatus.OPEN
    assert loaded.resolution is None
    assert loaded.version == 1
    assert loaded.deleted_at is None
    assert loaded.created_at.utcoffset() == timedelta(0)
    assert loaded.key == f"{loaded.project.key}-1"


def test_enumerations_are_stored_as_plain_text(db_session: Session) -> None:
    ticket = create_ticket(db_session, status=TicketStatus.IN_PROGRESS)

    stored = db_session.execute(
        text("SELECT type, priority, status FROM tickets WHERE id = :id"), {"id": ticket.id}
    ).one()

    assert tuple(stored) == ("bug", "medium", "in_progress")


def test_rows_written_in_one_transaction_keep_their_order(db_session: Session) -> None:
    first = create_ticket(db_session)
    second = create_ticket(db_session, project=first.project, reporter=first.reporter)

    assert first.created_at < second.created_at


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"title": ""}, "ck_tickets_title_length"),
        ({"title": "T" * 256}, "ck_tickets_title_length"),
        ({"description": "D" * 32_001}, "ck_tickets_description_length"),
        ({"status": TicketStatus.RESOLVED}, "ck_tickets_resolution_matches_status"),
        (
            {"status": TicketStatus.OPEN, "resolution": TicketResolution.FIXED},
            "ck_tickets_resolution_matches_status",
        ),
        ({"number": 0}, "ck_tickets_number_positive"),
    ],
)
def test_database_rejects_invalid_tickets(
    db_session: Session, overrides: dict[str, object], constraint: str
) -> None:
    db_session.add(new_ticket(db_session, **overrides))

    with pytest.raises(IntegrityError, match=constraint):
        db_session.commit()


@pytest.mark.parametrize(
    ("column", "value", "constraint"),
    [
        ("type", "epic", "ck_tickets_type"),
        ("priority", "critical", "ck_tickets_priority"),
        ("status", "done", "ck_tickets_status"),
    ],
)
def test_database_rejects_unknown_enumeration_values(
    db_session: Session, column: str, value: str, constraint: str
) -> None:
    ticket = create_ticket(db_session)

    with pytest.raises(IntegrityError, match=constraint):
        db_session.execute(
            text(f"UPDATE tickets SET {column} = :value WHERE id = :id"),
            {"value": value, "id": ticket.id},
        )


def test_database_rejects_a_reused_number_in_the_same_project(db_session: Session) -> None:
    ticket = create_ticket(db_session)
    db_session.add(
        Ticket(
            project=ticket.project,
            number=ticket.number,
            title="Again",
            type=TicketType.TASK,
            reporter=ticket.reporter,
            assignee=ticket.assignee,
        )
    )

    with pytest.raises(IntegrityError, match="uq_tickets_project_id_number"):
        db_session.commit()


@pytest.mark.parametrize("body", ["", "B" * 16_001])
def test_database_rejects_comment_bodies_outside_the_limits(db_session: Session, body: str) -> None:
    ticket = create_ticket(db_session)
    db_session.add(TicketComment(ticket=ticket, author=ticket.reporter, body=body))

    with pytest.raises(IntegrityError, match="ck_ticket_comments_body_length"):
        db_session.commit()


def test_database_rejects_a_duplicate_watcher(db_session: Session) -> None:
    ticket = create_ticket(db_session)
    db_session.add(TicketWatcher(ticket_id=ticket.id, user_id=ticket.reporter_id))
    db_session.commit()

    with pytest.raises(IntegrityError, match="pk_ticket_watchers"):
        db_session.execute(
            text("INSERT INTO ticket_watchers (ticket_id, user_id) VALUES (:ticket, :user)"),
            {"ticket": ticket.id, "user": ticket.reporter_id},
        )


def test_history_allows_a_system_actor_and_rejects_unknown_fields(db_session: Session) -> None:
    ticket = create_ticket(db_session)
    db_session.add(TicketHistory(ticket_id=ticket.id, actor_id=None, field=HistoryField.ASSIGNEE))
    db_session.commit()

    with pytest.raises(IntegrityError, match="ck_ticket_history_field"):
        db_session.execute(
            text("INSERT INTO ticket_history (ticket_id, field) VALUES (:ticket, 'labels')"),
            {"ticket": ticket.id},
        )
