"""Notifications and emails caused by ticket, comment, project, and user changes."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, aliased

from app.integrations.email.recording import RecordingEmailSender
from app.models import Notification, Project, User
from tests.api.tickets.conftest import CreateTicket, SignIn
from tests.support.factories import create_ticket

TITLE = "Payment page crashes on submit"
Recipient = aliased(User)
Actor = aliased(User)


def mention(user: User) -> str:
    return f"@[{user.display_name}](user:{user.id})"


def notifications(session: Session) -> set[tuple[str, str, str | None, str]]:
    """(recipient, kind, actor or None for the system, ticket id) for every notification."""
    rows = session.execute(
        select(
            Recipient.display_name, Notification.kind, Actor.display_name, Notification.ticket_id
        )
        .join(Recipient, Recipient.id == Notification.recipient_id)
        .outerjoin(Actor, Actor.id == Notification.actor_id)
    ).all()
    return {
        (recipient, str(kind), actor, str(ticket_id)) for recipient, kind, actor, ticket_id in rows
    }


def inbox(session: Session) -> set[tuple[str, str, str | None]]:
    """(recipient, kind, actor) ignoring the ticket, for single-ticket tests."""
    return {(recipient, kind, actor) for recipient, kind, actor, _ in notifications(session)}


def emails(sender: RecordingEmailSender) -> set[tuple[str, str]]:
    return {(message.to, message.subject) for message in sender.sent}


def forget(session: Session, sender: RecordingEmailSender) -> None:
    """Start an assertion from an empty inbox and outbox."""
    session.execute(delete(Notification))
    session.commit()
    sender.sent.clear()


def transition(client: TestClient, action: str, **extra: Any) -> dict[str, Any]:
    version = client.get("/api/tickets/AVR-1").json()["version"]
    response = client.post(
        "/api/tickets/AVR-1/transitions", json={"action": action, "version": version, **extra}
    )
    assert response.status_code == 200, response.json()
    return response.json()


@pytest.fixture
def assigned_ticket(
    client: TestClient,
    sign_in: SignIn,
    create_ticket_as: CreateTicket,
    avora: Project,
    reporter: User,
    avora_lead: User,
    developer: User,
    db_session: Session,
    email_sender: RecordingEmailSender,
) -> dict[str, Any]:
    """AVR-1 reported by `reporter` and assigned to `developer`; all three people watch it."""
    create_ticket_as(reporter)
    sign_in(avora_lead)
    response = client.put(
        "/api/tickets/AVR-1/assignee", json={"assignee_id": str(developer.id), "version": 1}
    )
    assert response.status_code == 200
    forget(db_session, email_sender)
    return response.json()


class TestCreate:
    def test_the_lead_hears_that_the_system_assigned_them(
        self,
        create_ticket_as: CreateTicket,
        avora: Project,
        reporter: User,
        db_session: Session,
        email_sender: RecordingEmailSender,
    ) -> None:
        create_ticket_as(reporter)

        assert inbox(db_session) == {("Avora Lead", "assigned", None)}
        assert emails(email_sender) == {
            ("avora.lead@optiminastic.com", f"Raise assigned you AVR-1: {TITLE}")
        }

    def test_a_lead_reporting_in_their_own_project_hears_nothing(
        self,
        create_ticket_as: CreateTicket,
        avora: Project,
        avora_lead: User,
        db_session: Session,
        email_sender: RecordingEmailSender,
    ) -> None:
        create_ticket_as(avora_lead)

        assert inbox(db_session) == set()
        assert email_sender.sent == []


class TestReassign:
    def test_the_new_assignee_is_notified_and_emailed(
        self,
        client: TestClient,
        sign_in: SignIn,
        create_ticket_as: CreateTicket,
        avora: Project,
        reporter: User,
        avora_lead: User,
        developer: User,
        db_session: Session,
        email_sender: RecordingEmailSender,
    ) -> None:
        create_ticket_as(reporter)
        forget(db_session, email_sender)
        sign_in(avora_lead)

        client.put(
            "/api/tickets/AVR-1/assignee", json={"assignee_id": str(developer.id), "version": 1}
        )

        assert inbox(db_session) == {("Dev One", "assigned", "Avora Lead")}
        assert emails(email_sender) == {
            ("dev.one@optiminastic.com", f"Avora Lead assigned you AVR-1: {TITLE}")
        }

    def test_assigning_a_ticket_to_yourself_sends_nothing(
        self,
        client: TestClient,
        sign_in: SignIn,
        create_ticket_as: CreateTicket,
        avora: Project,
        reporter: User,
        tech_lead: User,
        db_session: Session,
        email_sender: RecordingEmailSender,
    ) -> None:
        create_ticket_as(reporter)
        forget(db_session, email_sender)
        sign_in(tech_lead)

        response = client.put(
            "/api/tickets/AVR-1/assignee", json={"assignee_id": str(tech_lead.id), "version": 1}
        )

        assert response.status_code == 200
        assert inbox(db_session) == set()
        assert email_sender.sent == []


class TestComments:
    def test_watchers_hear_about_a_comment_and_mentioned_users_are_emailed(
        self,
        client: TestClient,
        sign_in: SignIn,
        assigned_ticket: dict[str, Any],
        outsider: User,
        reporter: User,
        tensor_lead: User,
        db_session: Session,
        email_sender: RecordingEmailSender,
    ) -> None:
        sign_in(outsider)

        response = client.post(
            "/api/tickets/AVR-1/comments",
            json={"body": f"{mention(reporter)} and {mention(tensor_lead)}, please check."},
        )

        assert response.status_code == 201
        assert inbox(db_session) == {
            ("Reporter", "mentioned", "Outsider"),
            ("Tensor Lead", "mentioned", "Outsider"),
            ("Avora Lead", "commented", "Outsider"),
            ("Dev One", "commented", "Outsider"),
        }
        assert emails(email_sender) == {
            ("reporter@optiminastic.com", f"Outsider mentioned you on AVR-1: {TITLE}"),
            ("tensor.lead@optiminastic.com", f"Outsider mentioned you on AVR-1: {TITLE}"),
        }

    def test_mentioning_yourself_sends_nothing_to_you(
        self,
        client: TestClient,
        sign_in: SignIn,
        assigned_ticket: dict[str, Any],
        developer: User,
        db_session: Session,
        email_sender: RecordingEmailSender,
    ) -> None:
        sign_in(developer)

        client.post("/api/tickets/AVR-1/comments", json={"body": f"Note to {mention(developer)}"})

        assert ("Dev One", "mentioned", "Dev One") not in inbox(db_session)
        assert {recipient for recipient, _, _ in inbox(db_session)} == {"Reporter", "Avora Lead"}
        assert email_sender.sent == []

    def test_an_edit_notifies_only_users_it_newly_mentions(
        self,
        client: TestClient,
        sign_in: SignIn,
        assigned_ticket: dict[str, Any],
        outsider: User,
        reporter: User,
        tensor_lead: User,
        db_session: Session,
        email_sender: RecordingEmailSender,
    ) -> None:
        sign_in(outsider)
        body = f"Ping {mention(reporter)}"
        comment = client.post("/api/tickets/AVR-1/comments", json={"body": body}).json()
        forget(db_session, email_sender)

        unchanged = client.patch(f"/api/comments/{comment['id']}", json={"body": body})
        edited = client.patch(
            f"/api/comments/{comment['id']}", json={"body": f"{body} and {mention(tensor_lead)}"}
        )

        assert (unchanged.status_code, edited.status_code) == (200, 200)
        assert inbox(db_session) == {("Tensor Lead", "mentioned", "Outsider")}
        assert emails(email_sender) == {
            ("tensor.lead@optiminastic.com", f"Outsider mentioned you on AVR-1: {TITLE}")
        }


class TestTransitions:
    def test_starting_and_stopping_progress_tell_watchers_without_email(
        self,
        client: TestClient,
        sign_in: SignIn,
        assigned_ticket: dict[str, Any],
        developer: User,
        db_session: Session,
        email_sender: RecordingEmailSender,
    ) -> None:
        sign_in(developer)

        transition(client, "start_progress")
        started = inbox(db_session)
        transition(client, "stop_progress")

        assert started == {
            ("Reporter", "status_changed", "Dev One"),
            ("Avora Lead", "status_changed", "Dev One"),
        }
        assert db_session.scalar(select(func.count()).select_from(Notification)) == 2 * len(started)
        assert email_sender.sent == []

    def test_resolving_emails_the_reporter_and_notifies_mentions_once(
        self,
        client: TestClient,
        sign_in: SignIn,
        assigned_ticket: dict[str, Any],
        developer: User,
        outsider: User,
        avora_lead: User,
        db_session: Session,
        email_sender: RecordingEmailSender,
    ) -> None:
        sign_in(developer)

        transition(
            client,
            "resolve",
            resolution="fixed",
            comment=f"Fixed; {mention(outsider)} and {mention(avora_lead)} can verify.",
        )

        assert inbox(db_session) == {
            ("Reporter", "resolved", "Dev One"),
            ("Avora Lead", "mentioned", "Dev One"),
            ("Outsider", "mentioned", "Dev One"),
        }
        assert emails(email_sender) == {
            ("reporter@optiminastic.com", f"Dev One resolved AVR-1: {TITLE}"),
            ("avora.lead@optiminastic.com", f"Dev One mentioned you on AVR-1: {TITLE}"),
            ("outsider@optiminastic.com", f"Dev One mentioned you on AVR-1: {TITLE}"),
        }

    def test_reopening_emails_the_assignee(
        self,
        client: TestClient,
        sign_in: SignIn,
        assigned_ticket: dict[str, Any],
        developer: User,
        reporter: User,
        db_session: Session,
        email_sender: RecordingEmailSender,
    ) -> None:
        sign_in(developer)
        transition(client, "resolve", resolution="fixed")
        forget(db_session, email_sender)
        sign_in(reporter)

        transition(client, "reopen", comment="Still broken on Safari.")

        assert inbox(db_session) == {
            ("Dev One", "reopened", "Reporter"),
            ("Avora Lead", "reopened", "Reporter"),
        }
        assert emails(email_sender) == {
            ("dev.one@optiminastic.com", f"Reporter reopened AVR-1: {TITLE}")
        }

    def test_closing_by_a_person_tells_watchers_without_email(
        self,
        client: TestClient,
        sign_in: SignIn,
        assigned_ticket: dict[str, Any],
        developer: User,
        reporter: User,
        db_session: Session,
        email_sender: RecordingEmailSender,
    ) -> None:
        sign_in(developer)
        transition(client, "resolve", resolution="fixed")
        forget(db_session, email_sender)
        sign_in(reporter)

        transition(client, "close")

        assert inbox(db_session) == {
            ("Dev One", "closed", "Reporter"),
            ("Avora Lead", "closed", "Reporter"),
        }
        assert email_sender.sent == []

    def test_a_failed_transition_notifies_nobody(
        self,
        client: TestClient,
        sign_in: SignIn,
        assigned_ticket: dict[str, Any],
        developer: User,
        db_session: Session,
        email_sender: RecordingEmailSender,
    ) -> None:
        sign_in(developer)

        response = client.post(
            "/api/tickets/AVR-1/transitions", json={"action": "start_progress", "version": 1}
        )

        assert response.status_code == 409
        assert inbox(db_session) == set()
        assert email_sender.sent == []


class TestAutomaticReassignments:
    @pytest.fixture
    def developer_ticket(self, db_session: Session, avora: Project, developer: User) -> str:
        return str(create_ticket(db_session, project=avora, assignee=developer).id)

    def test_member_removal_tells_the_lead_as_the_system_without_email(
        self,
        client: TestClient,
        sign_in: SignIn,
        developer_ticket: str,
        tech_lead: User,
        developer: User,
        db_session: Session,
        email_sender: RecordingEmailSender,
    ) -> None:
        sign_in(tech_lead)

        response = client.delete(f"/api/projects/AVR/members/{developer.id}")

        assert response.status_code == 204
        assert notifications(db_session) == {("Avora Lead", "assigned", None, developer_ticket)}
        assert email_sender.sent == []

    def test_a_lead_removing_a_member_is_not_told_about_tickets_returning_to_them(
        self,
        client: TestClient,
        sign_in: SignIn,
        developer_ticket: str,
        avora_lead: User,
        developer: User,
        db_session: Session,
    ) -> None:
        sign_in(avora_lead)

        response = client.delete(f"/api/projects/AVR/members/{developer.id}")

        assert response.status_code == 204
        assert notifications(db_session) == set()

    def test_a_lead_change_tells_the_new_lead(
        self,
        client: TestClient,
        sign_in: SignIn,
        db_session: Session,
        avora: Project,
        avora_lead: User,
        developer: User,
        tech_lead: User,
        email_sender: RecordingEmailSender,
    ) -> None:
        open_ticket = str(create_ticket(db_session, project=avora, assignee=avora_lead).id)
        sign_in(tech_lead)

        response = client.patch("/api/projects/AVR", json={"lead_id": str(developer.id)})

        assert response.status_code == 200
        assert notifications(db_session) == {("Dev One", "assigned", None, open_ticket)}
        assert email_sender.sent == []

    def test_deactivation_returns_tickets_and_tells_the_lead(
        self,
        client: TestClient,
        sign_in: SignIn,
        developer_ticket: str,
        tech_lead: User,
        developer: User,
        db_session: Session,
        email_sender: RecordingEmailSender,
    ) -> None:
        sign_in(tech_lead)

        response = client.patch(f"/api/users/{developer.id}", json={"status": "deactivated"})

        assert response.status_code == 200
        assert notifications(db_session) == {("Avora Lead", "assigned", None, developer_ticket)}
        assert email_sender.sent == []
