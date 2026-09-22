"""Notification writes, reads, read marks, and email queueing against PostgreSQL."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.domain.enums import NotificationKind, UserStatus
from app.domain.notification_rules import NotificationEvent, TicketPeople
from app.integrations.email.recording import RecordingEmailSender
from app.models import Notification, Ticket, User
from app.services.notification_emails import (
    NotificationEmails,
    deliver_committed_emails,
    ticket_url,
)
from app.services.notification_service import NotificationService
from tests.support.factories import create_project, create_ticket, create_user
from tests.support.queries import recorded_selects

NOW = datetime(2026, 9, 17, 9, 30, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
FRONTEND_ORIGIN = "https://raise.optiminastic.com"
K = NotificationKind
E = NotificationEvent


@dataclass(frozen=True)
class People:
    reporter: User
    lead: User
    developer: User
    watcher: User


@pytest.fixture
def people(db_session: Session) -> People:
    return People(
        reporter=create_user(
            db_session, email="reporter@optiminastic.com", display_name="Reporter"
        ),
        lead=create_user(db_session, email="lead@optiminastic.com", display_name="Avora Lead"),
        developer=create_user(db_session, email="dev.one@optiminastic.com", display_name="Dev One"),
        watcher=create_user(db_session, email="watcher@optiminastic.com", display_name="Watcher"),
    )


@pytest.fixture
def ticket(db_session: Session, people: People) -> Ticket:
    """AVR-1 reported by `reporter`, assigned to `developer`, watched by all three of them."""
    project = create_project(
        db_session, lead=people.lead, key="AVR", name="Avora", members=[people.developer]
    )
    return create_ticket(
        db_session,
        project=project,
        reporter=people.reporter,
        assignee=people.developer,
        title="Payment page crashes",
        watchers=[people.reporter, people.developer, people.watcher],
    )


def service(session: Session, **kwargs: object) -> NotificationService:
    return NotificationService(session, clock=lambda: NOW, **kwargs)  # type: ignore[arg-type]


def stored(session: Session) -> set[tuple[UUID, UUID | None, NotificationKind]]:
    rows = session.execute(
        select(Notification.recipient_id, Notification.actor_id, Notification.kind)
    ).all()
    return {(recipient_id, actor_id, kind) for recipient_id, actor_id, kind in rows}


def test_notify_writes_inside_the_callers_transaction_without_committing(
    db_session: Session, people: People, ticket: Ticket
) -> None:
    service(db_session).notify(E.COMMENTED, ticket=ticket, actor=people.watcher)

    assert stored(db_session) == {
        (people.reporter.id, people.watcher.id, K.COMMENTED),
        (people.developer.id, people.watcher.id, K.COMMENTED),
    }
    db_session.rollback()
    assert stored(db_session) == set()


def test_notify_resolved_reaches_watchers_with_the_actor(
    db_session: Session, people: People, ticket: Ticket
) -> None:
    service(db_session).notify(E.RESOLVED, ticket=ticket, actor=people.developer)

    assert stored(db_session) == {
        (people.reporter.id, people.developer.id, K.RESOLVED),
        (people.watcher.id, people.developer.id, K.RESOLVED),
    }


def test_a_new_ticket_notifies_the_assignee_as_assigned_by_the_system(
    db_session: Session, people: People, ticket: Ticket
) -> None:
    emails = NotificationEmails(db_session, frontend_origin=FRONTEND_ORIGIN)

    service(db_session, emails=emails).notify(E.CREATED, ticket=ticket, actor=people.reporter)
    db_session.commit()

    assert stored(db_session) == {(people.developer.id, None, K.ASSIGNED)}
    [queued] = emails.take_committed()
    assert queued.message.to == "dev.one@optiminastic.com"
    assert queued.message.subject == "Raise assigned you AVR-1: Payment page crashes"


def test_a_lead_reporting_in_their_own_project_gets_no_notification_or_email(
    db_session: Session, people: People
) -> None:
    project = create_project(db_session, lead=people.lead)
    own = create_ticket(db_session, project=project, reporter=people.lead, watchers=[people.lead])
    emails = NotificationEmails(db_session, frontend_origin=FRONTEND_ORIGIN)

    service(db_session, emails=emails).notify(E.CREATED, ticket=own, actor=people.lead)
    db_session.commit()

    assert stored(db_session) == set()
    assert emails.take_committed() == []


def test_notify_sees_an_assignment_made_earlier_in_the_transaction(
    db_session: Session, people: People, ticket: Ticket
) -> None:
    ticket.assignee = people.watcher

    service(db_session).notify(E.REASSIGNED, ticket=ticket, actor=people.lead)

    assert stored(db_session) == {(people.watcher.id, people.lead.id, K.ASSIGNED)}


def test_mentions_skip_unknown_and_deactivated_users_but_reach_invited_ones(
    db_session: Session, people: People, ticket: Ticket
) -> None:
    invited = create_user(db_session, status=UserStatus.INVITED)
    gone = create_user(db_session, status=UserStatus.DEACTIVATED)
    people.watcher.status = UserStatus.DEACTIVATED
    db_session.commit()

    service(db_session).notify(
        E.COMMENTED,
        ticket=ticket,
        actor=people.developer,
        mentioned_ids=[uuid4(), gone.id, invited.id],
    )

    assert stored(db_session) == {
        (invited.id, people.developer.id, K.MENTIONED),
        (people.reporter.id, people.developer.id, K.COMMENTED),
    }


def test_notify_many_writes_null_actor_notifications_for_many_tickets(
    db_session: Session, people: People, ticket: Ticket
) -> None:
    other = create_ticket(db_session, project=ticket.project, reporter=people.reporter)
    third = create_ticket(db_session, project=ticket.project, reporter=people.reporter)
    gone = create_user(db_session, status=UserStatus.DEACTIVATED)

    service(db_session).notify_many(
        E.AUTO_REASSIGNED,
        {
            ticket.id: TicketPeople(assignee_id=people.lead.id),
            other.id: TicketPeople(assignee_id=gone.id),
            third.id: TicketPeople(assignee_id=people.watcher.id),
        },
        actor_id=people.watcher.id,
    )

    rows = db_session.execute(
        select(Notification.ticket_id, Notification.recipient_id, Notification.actor_id)
    ).all()
    assert [tuple(row) for row in rows] == [(ticket.id, people.lead.id, None)]


def test_notify_many_refuses_events_that_send_email(
    db_session: Session, people: People, ticket: Ticket
) -> None:
    with pytest.raises(ValueError, match="email"):
        service(db_session).notify_many(
            E.REASSIGNED,
            {ticket.id: TicketPeople(assignee_id=people.lead.id)},
            actor_id=people.developer.id,
        )


@pytest.mark.parametrize("ticket_count", [1, 4])
def test_notify_many_uses_a_fixed_number_of_queries(
    db_session: Session, people: People, ticket_count: int
) -> None:
    tickets = [create_ticket(db_session, reporter=people.reporter) for _ in range(ticket_count)]
    targets = {
        item.id: TicketPeople(assignee_id=people.developer.id, reporter_id=people.reporter.id)
        for item in tickets
    }
    db_session.expunge_all()

    with recorded_selects(db_session) as statements:
        service(db_session).notify_many(E.AUTO_CLOSED, targets)

    assert len(statements) == 1
    assert len(stored(db_session)) == 2


def notify_comments(session: Session, ticket: Ticket, actors: list[User]) -> None:
    for actor in actors:
        service(session).notify(E.COMMENTED, ticket=ticket, actor=actor)
    session.commit()


def test_list_is_newest_first_with_pagination(
    db_session: Session, people: People, ticket: Ticket
) -> None:
    notify_comments(db_session, ticket, [people.developer, people.watcher, people.lead])

    first, total = service(db_session).list_notifications(
        actor=people.reporter, unread_only=False, page=1, page_size=2
    )
    second, _ = service(db_session).list_notifications(
        actor=people.reporter, unread_only=False, page=2, page_size=2
    )

    assert total == 3
    assert [entry.notification.actor_id for entry in first + second] == [
        people.lead.id,
        people.watcher.id,
        people.developer.id,
    ]
    assert {(entry.ticket_key, entry.ticket_title) for entry in first} == {
        ("AVR-1", "Payment page crashes")
    }


def test_unread_only_and_the_unread_count_ignore_read_notifications(
    db_session: Session, people: People, ticket: Ticket
) -> None:
    notify_comments(db_session, ticket, [people.developer, people.watcher])
    entries, _ = service(db_session).list_notifications(
        actor=people.reporter, unread_only=False, page=1, page_size=10
    )
    service(db_session).mark_read(actor=people.reporter, notification_id=entries[0].notification.id)

    unread, total = service(db_session).list_notifications(
        actor=people.reporter, unread_only=True, page=1, page_size=10
    )

    assert total == 1
    assert [entry.notification.id for entry in unread] == [entries[1].notification.id]
    assert service(db_session).count_unread(actor=people.reporter) == 1


def test_people_see_only_their_own_notifications(
    db_session: Session, people: People, ticket: Ticket
) -> None:
    notify_comments(db_session, ticket, [people.developer])

    listed, total = service(db_session).list_notifications(
        actor=people.developer, unread_only=False, page=1, page_size=10
    )

    assert (listed, total) == ([], 0)
    assert service(db_session).count_unread(actor=people.developer) == 0


def test_notifications_of_deleted_tickets_are_hidden_everywhere(
    db_session: Session, people: People, ticket: Ticket
) -> None:
    notify_comments(db_session, ticket, [people.developer])
    [entry], _ = service(db_session).list_notifications(
        actor=people.reporter, unread_only=False, page=1, page_size=10
    )
    ticket.deleted_at = NOW
    db_session.commit()

    assert service(db_session).list_notifications(
        actor=people.reporter, unread_only=False, page=1, page_size=10
    ) == ([], 0)
    assert service(db_session).count_unread(actor=people.reporter) == 0
    with pytest.raises(NotFoundError):
        service(db_session).mark_read(actor=people.reporter, notification_id=entry.notification.id)


@pytest.mark.parametrize("comment_count", [1, 5])
def test_listing_uses_a_fixed_number_of_queries(
    db_session: Session, people: People, ticket: Ticket, comment_count: int
) -> None:
    actors = [create_user(db_session) for _ in range(comment_count)]
    notify_comments(db_session, ticket, actors)
    reporter_id = people.reporter.id
    db_session.expunge_all()
    reporter = db_session.get(User, reporter_id)
    assert reporter is not None

    with recorded_selects(db_session) as statements:
        entries, total = service(db_session).list_notifications(
            actor=reporter, unread_only=False, page=1, page_size=10
        )
        actors_seen = [entry.notification.actor.email for entry in entries]  # type: ignore[union-attr]

    assert total == comment_count
    assert len(actors_seen) == comment_count
    # the count, then the notifications with their tickets and actors
    assert len(statements) == 2


def reporter_notification(session: Session, people: People) -> Notification:
    return session.scalars(
        select(Notification).where(Notification.recipient_id == people.reporter.id)
    ).one()


def test_mark_read_is_idempotent_and_keeps_the_first_read_time(
    db_session: Session, people: People, ticket: Ticket
) -> None:
    notify_comments(db_session, ticket, [people.developer])
    notification = reporter_notification(db_session, people)

    service(db_session).mark_read(actor=people.reporter, notification_id=notification.id)
    NotificationService(db_session, clock=lambda: LATER).mark_read(
        actor=people.reporter, notification_id=notification.id
    )

    db_session.refresh(notification)
    assert notification.read_at == NOW


@pytest.mark.parametrize("who", ["another user", "unknown id"])
def test_mark_read_of_a_notification_that_is_not_yours_is_not_found(
    db_session: Session, people: People, ticket: Ticket, who: str
) -> None:
    notify_comments(db_session, ticket, [people.developer])
    notification = reporter_notification(db_session, people)
    notification_id = notification.id if who == "another user" else uuid4()

    with pytest.raises(NotFoundError):
        service(db_session).mark_read(actor=people.lead, notification_id=notification_id)

    db_session.refresh(notification)
    assert notification.read_at is None


def test_mark_all_read_marks_only_your_unread_notifications(
    db_session: Session, people: People, ticket: Ticket
) -> None:
    notify_comments(db_session, ticket, [people.developer, people.lead])
    first = db_session.scalars(
        select(Notification).where(Notification.recipient_id == people.reporter.id)
    ).first()
    assert first is not None
    service(db_session).mark_read(actor=people.reporter, notification_id=first.id)

    NotificationService(db_session, clock=lambda: LATER).mark_all_read(actor=people.reporter)

    read_times = dict(
        db_session.execute(select(Notification.id, Notification.read_at)).tuples().all()
    )
    reporter_ids = set(
        db_session.scalars(
            select(Notification.id).where(Notification.recipient_id == people.reporter.id)
        )
    )
    assert read_times[first.id] == NOW
    assert {read_times[item] for item in reporter_ids - {first.id}} == {LATER}
    assert {read_times[item] for item in set(read_times) - reporter_ids} == {None}


@pytest.fixture
def emails(db_session: Session) -> NotificationEmails:
    return NotificationEmails(db_session, frontend_origin=FRONTEND_ORIGIN)


def test_emails_are_released_only_when_the_transaction_commits(
    db_session: Session, people: People, ticket: Ticket, emails: NotificationEmails
) -> None:
    service(db_session, emails=emails).notify(E.RESOLVED, ticket=ticket, actor=people.developer)

    assert emails.take_committed() == []
    db_session.commit()
    [queued] = emails.take_committed()

    reporter_notification = db_session.scalars(
        select(Notification).where(Notification.recipient_id == people.reporter.id)
    ).one()
    assert queued.notification_id == reporter_notification.id
    assert queued.message.to == "reporter@optiminastic.com"
    assert queued.message.subject == "Dev One resolved AVR-1: Payment page crashes"
    assert f"{FRONTEND_ORIGIN}/tickets/AVR-1" in queued.message.text_body
    assert emails.take_committed() == []


def test_rolled_back_emails_are_never_released(
    db_session: Session, people: People, ticket: Ticket, emails: NotificationEmails
) -> None:
    service(db_session, emails=emails).notify(E.RESOLVED, ticket=ticket, actor=people.developer)
    db_session.rollback()
    db_session.commit()

    assert emails.take_committed() == []


@pytest.mark.parametrize(
    ("event", "actor", "mentioned", "emailed"),
    [
        (E.CREATED, "reporter", (), {"dev.one@optiminastic.com"}),
        (E.REASSIGNED, "lead", (), {"dev.one@optiminastic.com"}),
        (E.COMMENTED, "developer", ("watcher",), {"watcher@optiminastic.com"}),
        (E.PROGRESS_CHANGED, "developer", (), set()),
        (E.RESOLVED, "developer", (), {"reporter@optiminastic.com"}),
        (E.REOPENED, "reporter", (), {"dev.one@optiminastic.com"}),
        (E.CLOSED, "reporter", (), set()),
    ],
)
def test_emails_go_to_the_recipients_the_rules_name(
    db_session: Session,
    people: People,
    ticket: Ticket,
    emails: NotificationEmails,
    event: NotificationEvent,
    actor: str,
    mentioned: tuple[str, ...],
    emailed: set[str],
) -> None:
    mentioned_ids = [getattr(people, name).id for name in mentioned]

    service(db_session, emails=emails).notify(
        event, ticket=ticket, actor=getattr(people, actor), mentioned_ids=mentioned_ids
    )
    db_session.commit()

    assert {queued.message.to for queued in emails.take_committed()} == emailed


def test_without_smtp_in_app_notifications_are_still_written(
    db_session: Session, people: People, ticket: Ticket
) -> None:
    service(db_session, emails=None).notify(E.RESOLVED, ticket=ticket, actor=people.developer)
    db_session.commit()

    assert (people.reporter.id, people.developer.id, K.RESOLVED) in stored(db_session)


def test_delivery_sends_committed_emails_once(
    db_session: Session, people: People, ticket: Ticket, emails: NotificationEmails
) -> None:
    sender = RecordingEmailSender()
    service(db_session, emails=emails).notify(E.RESOLVED, ticket=ticket, actor=people.developer)
    db_session.commit()

    deliver_committed_emails(emails, sender)
    deliver_committed_emails(emails, sender)

    assert [message.to for message in sender.sent] == ["reporter@optiminastic.com"]


def test_delivery_failures_are_logged_with_the_notification_id_and_never_raise(
    db_session: Session,
    people: People,
    ticket: Ticket,
    emails: NotificationEmails,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service(db_session, emails=emails).notify(E.RESOLVED, ticket=ticket, actor=people.developer)
    db_session.commit()
    notification_id = db_session.scalars(
        select(Notification.id).where(Notification.recipient_id == people.reporter.id)
    ).one()

    with caplog.at_level(logging.INFO):
        deliver_committed_emails(emails, RecordingEmailSender(unavailable=True))

    [warning] = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert str(notification_id) in warning.getMessage()
    assert "@optiminastic.com" not in caplog.text
    assert "Payment page crashes" not in caplog.text


def test_an_email_that_cannot_be_rendered_is_logged_and_the_notification_kept(
    db_session: Session, people: People, ticket: Ticket, caplog: pytest.LogCaptureFixture
) -> None:
    broken = NotificationEmails(db_session, frontend_origin="not-a-web-origin")

    with caplog.at_level(logging.ERROR):
        service(db_session, emails=broken).notify(E.RESOLVED, ticket=ticket, actor=people.developer)
    db_session.commit()

    notification_id = db_session.scalars(
        select(Notification.id).where(Notification.recipient_id == people.reporter.id)
    ).one()
    assert broken.take_committed() == []
    assert str(notification_id) in caplog.text
    assert "@optiminastic.com" not in caplog.text


@pytest.mark.parametrize("origin", [FRONTEND_ORIGIN, f"{FRONTEND_ORIGIN}/"])
def test_ticket_links_point_to_the_ticket_page(origin: str) -> None:
    assert ticket_url(origin, "AVR-42") == "https://raise.optiminastic.com/tickets/AVR-42"
