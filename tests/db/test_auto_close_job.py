"""The auto-close job against PostgreSQL: what closes, what it writes, and overlapping runs."""

import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import AUTO_CLOSE_AFTER, AUTO_CLOSE_AFTER_DAYS
from app.db.database import Database
from app.domain.enums import (
    HistoryField,
    NotificationKind,
    TicketResolution,
    TicketStatus,
    UserStatus,
)
from app.jobs import auto_close
from app.models import Notification, Project, Ticket, TicketHistory, User
from app.services.auto_close_service import AutoCloseService
from tests.support.factories import create_project, create_ticket, create_user

NOW = datetime(2026, 9, 17, 9, 0, tzinfo=UTC)
DUE = NOW - AUTO_CLOSE_AFTER - timedelta(minutes=1)
PARALLEL_RUNS = 2
SMALL_BATCH = 2


def clock() -> datetime:
    return NOW


def resolved_ticket(
    session: Session,
    project: Project,
    *,
    resolved_at: datetime = DUE,
    reporter: User | None = None,
    assignee: User | None = None,
    resolution: TicketResolution = TicketResolution.FIXED,
    deleted: bool = False,
) -> Ticket:
    ticket = create_ticket(
        session,
        project=project,
        reporter=reporter,
        assignee=assignee,
        status=TicketStatus.RESOLVED,
        resolution=resolution,
        deleted=deleted,
    )
    ticket.resolved_at = resolved_at
    session.commit()
    return ticket


def close_due(session: Session, *, batch_size: int = SMALL_BATCH) -> int:
    return AutoCloseService(session, clock=clock).close_due_tickets(batch_size=batch_size)


def history_of(
    session: Session, ticket: Ticket
) -> list[tuple[HistoryField, UUID | None, str, str]]:
    rows = session.execute(
        select(
            TicketHistory.field,
            TicketHistory.actor_id,
            TicketHistory.old_value,
            TicketHistory.new_value,
        ).where(TicketHistory.ticket_id == ticket.id)
    ).all()
    return [tuple(row) for row in rows]  # type: ignore[misc]


def notifications_of(session: Session, ticket: Ticket) -> set[tuple[UUID, UUID | None, str]]:
    rows = session.execute(
        select(Notification.recipient_id, Notification.actor_id, Notification.kind).where(
            Notification.ticket_id == ticket.id
        )
    ).all()
    return {tuple(row) for row in rows}  # type: ignore[misc]


@pytest.fixture
def lead(db_session: Session) -> User:
    return create_user(db_session, display_name="Avora Lead")


@pytest.fixture
def reporter(db_session: Session) -> User:
    return create_user(db_session, display_name="Reporter")


@pytest.fixture
def project(db_session: Session, lead: User) -> Project:
    return create_project(db_session, lead=lead)


def test_auto_close_after_is_seven_days() -> None:
    assert AUTO_CLOSE_AFTER == timedelta(days=AUTO_CLOSE_AFTER_DAYS) == timedelta(days=7)


def test_only_resolved_tickets_older_than_the_threshold_close(
    db_session: Session, project: Project, reporter: User, lead: User
) -> None:
    due = resolved_ticket(db_session, project, reporter=reporter)
    recent = resolved_ticket(db_session, project, resolved_at=NOW - timedelta(days=6))
    on_the_boundary = resolved_ticket(db_session, project, resolved_at=NOW - AUTO_CLOSE_AFTER)
    unresolved = [
        create_ticket(db_session, project=project, status=status)
        for status in (TicketStatus.OPEN, TicketStatus.IN_PROGRESS, TicketStatus.REOPENED)
    ]
    deleted = resolved_ticket(db_session, project, deleted=True)
    archived = create_project(db_session, lead=lead, archived=True)
    in_archived_project = resolved_ticket(db_session, archived)

    closed = close_due(db_session)

    db_session.expire_all()
    assert closed == 1
    assert due.status == TicketStatus.CLOSED
    untouched = [recent, on_the_boundary, deleted, in_archived_project]
    assert {ticket.status for ticket in untouched} == {TicketStatus.RESOLVED}
    assert [ticket.status for ticket in unresolved] == [
        TicketStatus.OPEN,
        TicketStatus.IN_PROGRESS,
        TicketStatus.REOPENED,
    ]


def test_closing_keeps_the_resolution_and_records_the_system_change(
    db_session: Session, project: Project, reporter: User, lead: User
) -> None:
    ticket = resolved_ticket(
        db_session, project, reporter=reporter, resolution=TicketResolution.WONT_FIX
    )
    before_version, before_updated_at = ticket.version, ticket.updated_at

    close_due(db_session)

    db_session.expire_all()
    assert ticket.status == TicketStatus.CLOSED
    assert ticket.resolution == TicketResolution.WONT_FIX
    assert ticket.resolved_at == DUE
    assert ticket.closed_at == NOW
    assert ticket.version == before_version + 1
    assert ticket.updated_at > before_updated_at
    assert history_of(db_session, ticket) == [(HistoryField.STATUS, None, "resolved", "closed")]
    assert notifications_of(db_session, ticket) == {
        (reporter.id, None, NotificationKind.AUTO_CLOSED),
        (lead.id, None, NotificationKind.AUTO_CLOSED),
    }


def test_a_reporter_who_is_also_the_assignee_is_notified_once(
    db_session: Session, project: Project, lead: User
) -> None:
    ticket = resolved_ticket(db_session, project, reporter=lead, assignee=lead)

    close_due(db_session)

    assert notifications_of(db_session, ticket) == {(lead.id, None, NotificationKind.AUTO_CLOSED)}


def test_a_deactivated_reporter_does_not_stop_auto_close(
    db_session: Session, project: Project, reporter: User, lead: User
) -> None:
    ticket = resolved_ticket(db_session, project, reporter=reporter)
    reporter.status = UserStatus.DEACTIVATED
    db_session.commit()

    closed = close_due(db_session)

    db_session.expire_all()
    assert closed == 1
    assert ticket.status == TicketStatus.CLOSED
    assert notifications_of(db_session, ticket) == {(lead.id, None, NotificationKind.AUTO_CLOSED)}


def test_a_repeated_run_changes_nothing(
    db_session: Session, project: Project, reporter: User
) -> None:
    ticket = resolved_ticket(db_session, project, reporter=reporter)
    close_due(db_session)
    db_session.expire_all()
    version = ticket.version

    closed_again = close_due(db_session)

    db_session.expire_all()
    assert closed_again == 0
    assert ticket.version == version
    assert len(history_of(db_session, ticket)) == 1
    assert len(notifications_of(db_session, ticket)) == 2


def test_every_due_ticket_closes_across_batches(
    db_session: Session, project: Project, reporter: User
) -> None:
    tickets = [
        resolved_ticket(
            db_session, project, reporter=reporter, resolved_at=DUE - timedelta(hours=n)
        )
        for n in range(2 * SMALL_BATCH + 1)
    ]

    closed = close_due(db_session, batch_size=SMALL_BATCH)

    db_session.expire_all()
    assert closed == len(tickets)
    assert {ticket.status for ticket in tickets} == {TicketStatus.CLOSED}


@dataclass
class CommittedRows:
    """Rows committed for real so other connections see them; purged after the test."""

    session: Session
    project_ids: list[UUID] = field(default_factory=list)
    user_ids: list[UUID] = field(default_factory=list)

    def user(self) -> User:
        user = create_user(self.session, email=f"committed-{uuid4().hex}@optiminastic.com")
        self.user_ids.append(user.id)
        return user

    def project(self, lead: User) -> Project:
        project = create_project(
            self.session, lead=lead, key=f"C{uuid4().hex[:9].upper()}", name=uuid4().hex
        )
        self.project_ids.append(project.id)
        return project

    def purge(self) -> None:
        self.session.rollback()
        ticket_ids = "SELECT id FROM tickets WHERE project_id = ANY(:projects)"
        statements = (
            f"DELETE FROM notifications WHERE ticket_id IN ({ticket_ids})",
            f"DELETE FROM ticket_history WHERE ticket_id IN ({ticket_ids})",
            f"DELETE FROM ticket_watchers WHERE ticket_id IN ({ticket_ids})",
            "DELETE FROM tickets WHERE project_id = ANY(:projects)",
            "DELETE FROM project_members WHERE project_id = ANY(:projects)",
            "DELETE FROM projects WHERE id = ANY(:projects)",
            "DELETE FROM users WHERE id = ANY(:users)",
        )
        parameters = {"projects": self.project_ids, "users": self.user_ids}
        for statement in statements:
            self.session.execute(text(statement), parameters)
        self.session.commit()


@pytest.fixture
def committed(migrated_database: Database) -> Iterator[CommittedRows]:
    session = migrated_database.session()
    rows = CommittedRows(session)
    try:
        yield rows
    finally:
        rows.purge()
        session.close()


def committed_tickets(committed: CommittedRows, count: int) -> list[Ticket]:
    lead = committed.user()
    project = committed.project(lead)
    return [
        resolved_ticket(committed.session, project, resolved_at=DUE - timedelta(hours=n))
        for n in range(count)
    ]


def counts_per_ticket(session: Session, model: type, tickets: list[Ticket]) -> dict[UUID, int]:
    ids = [ticket.id for ticket in tickets]
    rows = session.execute(
        select(model.ticket_id, func.count())  # type: ignore[attr-defined]
        .where(model.ticket_id.in_(ids))  # type: ignore[attr-defined]
        .group_by(model.ticket_id)  # type: ignore[attr-defined]
    ).all()
    return dict(rows)  # type: ignore[arg-type]


def test_a_run_skips_tickets_another_run_holds_without_waiting(
    migrated_database: Database, committed: CommittedRows
) -> None:
    held, *others = committed_tickets(committed, 3)

    with migrated_database.session() as other_run:
        other_run.execute(text("SELECT id FROM tickets WHERE id = :id FOR UPDATE"), {"id": held.id})
        first = auto_close.run(migrated_database, clock=clock, batch_size=SMALL_BATCH)
        other_run.rollback()
    second = auto_close.run(migrated_database, clock=clock, batch_size=SMALL_BATCH)

    assert (first, second) == (len(others), 1)
    tickets = [held, *others]
    assert counts_per_ticket(committed.session, TicketHistory, tickets) == {
        ticket.id: 1 for ticket in tickets
    }


def test_overlapping_runs_close_each_ticket_once(
    migrated_database: Database, committed: CommittedRows
) -> None:
    tickets = committed_tickets(committed, 6)
    barrier = threading.Barrier(PARALLEL_RUNS)

    def run_once(_: int) -> int:
        with migrated_database.session() as session:
            barrier.wait()
            return close_due(session, batch_size=SMALL_BATCH)

    with ThreadPoolExecutor(max_workers=PARALLEL_RUNS) as pool:
        closed = list(pool.map(run_once, range(PARALLEL_RUNS)))

    assert sum(closed) == len(tickets)
    statuses = set(
        committed.session.scalars(
            select(Ticket.status).where(Ticket.id.in_([ticket.id for ticket in tickets]))
        )
    )
    assert statuses == {TicketStatus.CLOSED}
    assert counts_per_ticket(committed.session, TicketHistory, tickets) == {
        ticket.id: 1 for ticket in tickets
    }
    # The lead reported and is assigned each ticket, so one notification per ticket.
    assert counts_per_ticket(committed.session, Notification, tickets) == {
        ticket.id: 1 for ticket in tickets
    }


def test_main_uses_the_configured_database(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, committed: CommittedRows
) -> None:
    [ticket] = committed_tickets(committed, 1)
    ticket.resolved_at = datetime.now(UTC) - AUTO_CLOSE_AFTER - timedelta(hours=1)
    committed.session.commit()
    monkeypatch.setattr(auto_close, "get_settings", lambda: settings)

    auto_close.main()

    committed.session.expire_all()
    assert ticket.status == TicketStatus.CLOSED


def test_the_job_logs_only_the_count(
    migrated_database: Database, committed: CommittedRows, caplog: pytest.LogCaptureFixture
) -> None:
    committed_tickets(committed, 1)

    with caplog.at_level("INFO", logger=auto_close.logger.name):
        auto_close.run(migrated_database, clock=clock)

    assert [record.getMessage() for record in caplog.records] == ["Auto-close closed 1 tickets"]
