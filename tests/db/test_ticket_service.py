"""Ticket service behavior the HTTP tests cannot reach: query counts and real concurrency."""

import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import TicketConflictError
from app.db.database import Database
from app.domain.enums import SortOrder, TicketPriority, TicketSort, TicketStatus, TicketType
from app.domain.tickets import TicketEdits
from app.models import Project, User
from app.services.comment_service import CommentService
from app.services.ticket_service import TicketListRequest, TicketService
from tests.support.factories import create_project, create_ticket, create_user
from tests.support.queries import recorded_selects

PARALLEL_CREATES = 8
LOCK_WAIT_TIMEOUT_SECONDS = 10
LOCK_POLL_INTERVAL_SECONDS = 0.05


@pytest.mark.parametrize("tickets_per_project", [1, 4])
def test_listing_tickets_uses_a_fixed_number_of_queries(
    db_session: Session, tickets_per_project: int
) -> None:
    viewer = create_user(db_session)
    for _ in range(2):
        project = create_project(db_session, lead=create_user(db_session))
        for _ in range(tickets_per_project):
            create_ticket(
                db_session,
                project=project,
                reporter=create_user(db_session),
                assignee=create_user(db_session),
                watchers=[viewer],
            )
    db_session.expunge_all()
    request = TicketListRequest(
        statuses=(TicketStatus.OPEN,),
        types=(TicketType.BUG,),
        priorities=(TicketPriority.MEDIUM,),
        watching=True,
        query="ticket",
        sort=TicketSort.PRIORITY,
        order=SortOrder.ASC,
    )

    with recorded_selects(db_session) as statements:
        tickets, total = TicketService(db_session).list_tickets(
            actor=viewer, request=request, page=1, page_size=10
        )
        summaries = [
            (ticket.key, ticket.project.name, ticket.reporter.email, ticket.assignee.email)
            for ticket in tickets
        ]

    assert total == 2 * tickets_per_project
    assert len(summaries) == total
    assert len(statements) == 2


def test_ticket_detail_uses_a_fixed_number_of_queries(db_session: Session) -> None:
    ticket = create_ticket(db_session, watchers=[create_user(db_session)])
    viewer = create_user(db_session)
    key = ticket.key
    db_session.expunge_all()

    with recorded_selects(db_session) as statements:
        details = TicketService(db_session).get_ticket(actor=viewer, key=key)

    assert (details.watcher_count, details.is_watching, details.comment_count) == (1, False, 0)
    assert details.permissions.can_comment is True
    # the ticket with its project and people, then the watcher and comment counts
    assert len(statements) == 2


@pytest.mark.parametrize("reassignments", [1, 5])
def test_listing_history_uses_a_fixed_number_of_queries(
    db_session: Session, reassignments: int
) -> None:
    tech_lead = create_user(db_session, is_tech_lead=True)
    ticket = create_ticket(db_session)
    service = TicketService(db_session)
    for version in range(1, reassignments + 1):
        service.assign_ticket(
            actor=tech_lead,
            key=ticket.key,
            assignee_id=create_user(db_session).id,
            version=version,
        )
    key = ticket.key
    db_session.expunge_all()

    with recorded_selects(db_session) as statements:
        entries, total = TicketService(db_session).list_history(key=key, page=1, page_size=50)
        people = [(item.history.actor, item.old_user, item.new_user) for item in entries]

    assert total == reassignments
    assert all(old and new for _, old, new in people)
    # the ticket, the count, the entries with their actors, and the assignee summaries
    assert len(statements) == 4


@pytest.mark.parametrize("comments", [1, 5])
def test_listing_comments_uses_a_fixed_number_of_queries(
    db_session: Session, comments: int
) -> None:
    ticket = create_ticket(db_session)
    service = CommentService(db_session)
    for number in range(comments):
        service.add_comment(actor=create_user(db_session), key=ticket.key, body=f"Note {number}")
    key = ticket.key
    viewer = create_user(db_session)
    db_session.expunge_all()

    with recorded_selects(db_session) as statements:
        listed, total = CommentService(db_session).list_comments(
            actor=viewer, key=key, page=1, page_size=50
        )
        authors = [item.comment.author.email for item in listed]

    assert total == comments
    assert len(authors) == comments
    # the ticket, the count, and the comments with their authors
    assert len(statements) == 3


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
            f"DELETE FROM ticket_history WHERE ticket_id IN ({ticket_ids})",
            f"DELETE FROM ticket_watchers WHERE ticket_id IN ({ticket_ids})",
            f"DELETE FROM ticket_comments WHERE ticket_id IN ({ticket_ids})",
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


def test_parallel_creates_in_one_project_get_unique_consecutive_numbers(
    migrated_database: Database, committed: CommittedRows
) -> None:
    lead = committed.user()
    project = committed.project(lead)
    barrier = threading.Barrier(PARALLEL_CREATES)

    def create_one(_: int) -> int:
        with migrated_database.session() as session:
            actor = session.get(User, lead.id)
            assert actor is not None
            barrier.wait()
            details = TicketService(session).create_ticket(
                actor=actor,
                project_key=project.key,
                title="Race",
                description="",
                type=TicketType.BUG,
                priority=TicketPriority.MEDIUM,
            )
            return details.ticket.number

    with ThreadPoolExecutor(max_workers=PARALLEL_CREATES) as pool:
        numbers = list(pool.map(create_one, range(PARALLEL_CREATES)))

    assert sorted(numbers) == list(range(1, PARALLEL_CREATES + 1))


def test_an_update_waiting_on_a_locked_ticket_sees_the_newer_version(
    migrated_database: Database, committed: CommittedRows
) -> None:
    lead = committed.user()
    ticket = create_ticket(committed.session, project=committed.project(lead))
    key, ticket_id = ticket.key, ticket.id
    conflicts: list[TicketConflictError] = []

    def stale_update() -> None:
        with migrated_database.session() as session:
            actor = session.get(User, lead.id)
            assert actor is not None
            try:
                TicketService(session).update_ticket(
                    actor=actor, key=key, edits=TicketEdits(title="Second"), version=1
                )
            except TicketConflictError as exc:
                conflicts.append(exc)

    with migrated_database.session() as first:
        first.execute(text("SELECT id FROM tickets WHERE id = :id FOR UPDATE"), {"id": ticket_id})
        locker_pid = first.scalar(text("SELECT pg_backend_pid()"))
        waiter = threading.Thread(target=stale_update)
        waiter.start()
        _wait_until_blocked_by(migrated_database, locker_pid)
        first.execute(
            text("UPDATE tickets SET title = 'First', version = 2 WHERE id = :id"),
            {"id": ticket_id},
        )
        first.commit()
    waiter.join(LOCK_WAIT_TIMEOUT_SECONDS)

    assert len(conflicts) == 1
    stored = committed.session.execute(
        text("SELECT title, version FROM tickets WHERE id = :id"), {"id": ticket_id}
    ).one()
    assert tuple(stored) == ("First", 2)


def _wait_until_blocked_by(database: Database, locker_pid: int) -> None:
    """Polls from fresh connections, because activity views are frozen inside a transaction."""
    query = text("SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))")
    deadline = time.monotonic() + LOCK_WAIT_TIMEOUT_SECONDS
    while True:
        with database.engine.connect() as connection:
            if connection.scalar(query, {"pid": locker_pid}):
                return
        assert time.monotonic() < deadline, "the second update never waited for the row lock"
        time.sleep(LOCK_POLL_INTERVAL_SECONDS)
