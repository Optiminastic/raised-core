"""Notification endpoints and email delivery after commit, through the HTTP API."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentUser, DbSession, get_session
from app.api.routes.notifications import NotificationServiceDep
from app.core.config import Settings
from app.core.constants import CLIENT_HEADER_NAME, CLIENT_HEADER_VALUE, MAX_PAGE_SIZE
from app.core.errors import TicketConflictError
from app.db.database import Database
from app.domain.notification_rules import NotificationEvent, TicketPeople
from app.integrations.email.recording import RecordingEmailSender
from app.integrations.email.smtp import SmtpEmailSender
from app.main import create_app
from app.models import Notification, Ticket, User
from app.services.notification_service import NotificationService
from tests.conftest import TEST_FRONTEND_ORIGIN
from tests.support.factories import create_project, create_ticket, create_user, sign_in_as
from tests.support.fakes import FakeGoogleVerifier

NOTIFICATION_FIELDS = {"id", "kind", "ticket", "actor", "created_at", "read_at"}
USER_SUMMARY_FIELDS = {"id", "email", "display_name", "avatar_url", "status"}
SMTP_SETTINGS = {"smtp_host": "localhost", "smtp_port": 1025, "smtp_security": "none"}
TEST_ROUTE = "/api/test/tickets/{ticket_id}/resolved"

SignIn = Callable[[User], None]


@pytest.fixture
def sign_in(client: TestClient, settings: Settings) -> SignIn:
    def sign_in_user(user: User) -> None:
        sign_in_as(client, settings, user)

    return sign_in_user


@pytest.fixture
def reporter(db_session: Session) -> User:
    return create_user(db_session, email="reporter@optiminastic.com", display_name="Reporter")


@pytest.fixture
def developer(db_session: Session) -> User:
    return create_user(db_session, email="dev.one@optiminastic.com", display_name="Dev One")


@pytest.fixture
def lead(db_session: Session) -> User:
    return create_user(db_session, email="avora.lead@optiminastic.com", display_name="Avora Lead")


@pytest.fixture
def ticket(db_session: Session, reporter: User, developer: User, lead: User) -> Ticket:
    """AVR-1 reported by `reporter`, assigned to `developer`, watched by both."""
    project = create_project(db_session, lead=lead, key="AVR", name="Avora", members=[developer])
    return create_ticket(
        db_session,
        project=project,
        reporter=reporter,
        assignee=developer,
        title="Payment page crashes",
        watchers=[reporter, developer],
    )


def notify(session: Session, event: NotificationEvent, ticket: Ticket, actor: User) -> None:
    NotificationService(session).notify(event, ticket=ticket, actor=actor)
    session.commit()


def items(response: Any) -> list[dict[str, Any]]:
    assert response.status_code == 200, response.json()
    return response.json()["items"]


def test_list_returns_the_notification_contract(
    client: TestClient,
    sign_in: SignIn,
    db_session: Session,
    ticket: Ticket,
    reporter: User,
    developer: User,
) -> None:
    notify(db_session, NotificationEvent.RESOLVED, ticket, developer)
    sign_in(reporter)

    response = client.get("/api/notifications")

    body = response.json()
    assert response.status_code == 200
    assert (body["total"], body["page"], body["page_size"]) == (1, 1, 25)
    [item] = body["items"]
    assert set(item) == NOTIFICATION_FIELDS
    assert item["kind"] == "resolved"
    assert item["ticket"] == {"key": "AVR-1", "title": "Payment page crashes"}
    assert set(item["actor"]) == USER_SUMMARY_FIELDS
    assert item["actor"]["display_name"] == "Dev One"
    assert item["created_at"].endswith("Z")
    assert item["read_at"] is None
    UUID(item["id"])


def test_a_system_notification_has_a_null_actor(
    client: TestClient, sign_in: SignIn, db_session: Session, ticket: Ticket, lead: User
) -> None:
    NotificationService(db_session).notify_many(
        NotificationEvent.AUTO_CLOSED,
        {ticket.id: TicketPeople(assignee_id=lead.id, reporter_id=lead.id)},
    )
    db_session.commit()
    sign_in(lead)

    [item] = items(client.get("/api/notifications"))

    assert (item["kind"], item["actor"]) == ("auto_closed", None)


def test_list_is_newest_first_and_paginates(
    client: TestClient,
    sign_in: SignIn,
    db_session: Session,
    ticket: Ticket,
    reporter: User,
    developer: User,
) -> None:
    for event in (
        NotificationEvent.PROGRESS_CHANGED,
        NotificationEvent.RESOLVED,
        NotificationEvent.COMMENTED,
    ):
        notify(db_session, event, ticket, developer)
    sign_in(reporter)

    first = client.get("/api/notifications", params={"page_size": 2}).json()
    second = client.get("/api/notifications", params={"page": 2, "page_size": 2}).json()

    assert first["total"] == second["total"] == 3
    kinds = [item["kind"] for item in first["items"] + second["items"]]
    assert kinds == ["commented", "resolved", "status_changed"]


def test_unread_only_and_unread_count(
    client: TestClient,
    sign_in: SignIn,
    db_session: Session,
    ticket: Ticket,
    reporter: User,
    developer: User,
) -> None:
    notify(db_session, NotificationEvent.COMMENTED, ticket, developer)
    notify(db_session, NotificationEvent.RESOLVED, ticket, developer)
    sign_in(reporter)
    newest = items(client.get("/api/notifications"))[0]

    marked = client.post(f"/api/notifications/{newest['id']}/read")

    assert marked.status_code == 204
    assert client.get("/api/notifications/unread-count").json() == {"count": 1}
    unread = client.get("/api/notifications", params={"unread_only": "true"}).json()
    assert unread["total"] == 1
    assert [item["kind"] for item in unread["items"]] == ["commented"]
    [read] = [item for item in items(client.get("/api/notifications")) if item["read_at"]]
    assert read["id"] == newest["id"]
    assert read["read_at"].endswith("Z")


def test_mark_read_is_idempotent(
    client: TestClient,
    sign_in: SignIn,
    db_session: Session,
    ticket: Ticket,
    reporter: User,
    developer: User,
) -> None:
    notify(db_session, NotificationEvent.COMMENTED, ticket, developer)
    sign_in(reporter)
    [item] = items(client.get("/api/notifications"))

    first = client.post(f"/api/notifications/{item['id']}/read")
    read_at = items(client.get("/api/notifications"))[0]["read_at"]
    second = client.post(f"/api/notifications/{item['id']}/read")

    assert (first.status_code, second.status_code) == (204, 204)
    assert items(client.get("/api/notifications"))[0]["read_at"] == read_at


def test_another_users_notification_is_not_found(
    client: TestClient,
    sign_in: SignIn,
    db_session: Session,
    ticket: Ticket,
    reporter: User,
    developer: User,
    lead: User,
) -> None:
    notify(db_session, NotificationEvent.COMMENTED, ticket, lead)
    sign_in(reporter)
    [item] = items(client.get("/api/notifications"))
    sign_in(developer)

    response = client.post(f"/api/notifications/{item['id']}/read")

    assert response.status_code == 404
    assert response.json()["error"] == "not_found"
    sign_in(reporter)
    assert client.get("/api/notifications/unread-count").json() == {"count": 1}


def test_an_unknown_notification_is_not_found(
    client: TestClient, sign_in: SignIn, reporter: User
) -> None:
    sign_in(reporter)

    response = client.post(f"/api/notifications/{uuid4()}/read")

    assert (response.status_code, response.json()["error"]) == (404, "not_found")


def test_read_all_marks_only_your_notifications_and_is_idempotent(
    client: TestClient,
    sign_in: SignIn,
    db_session: Session,
    ticket: Ticket,
    reporter: User,
    developer: User,
    lead: User,
) -> None:
    notify(db_session, NotificationEvent.COMMENTED, ticket, lead)
    notify(db_session, NotificationEvent.RESOLVED, ticket, lead)
    sign_in(reporter)

    first = client.post("/api/notifications/read-all")
    second = client.post("/api/notifications/read-all")

    assert (first.status_code, second.status_code) == (204, 204)
    assert client.get("/api/notifications/unread-count").json() == {"count": 0}
    sign_in(developer)
    assert client.get("/api/notifications/unread-count").json() == {"count": 2}


def test_notifications_of_a_deleted_ticket_are_hidden(
    client: TestClient,
    sign_in: SignIn,
    db_session: Session,
    ticket: Ticket,
    reporter: User,
    developer: User,
) -> None:
    notify(db_session, NotificationEvent.COMMENTED, ticket, developer)
    notification_id = db_session.scalars(
        select(Notification.id).where(Notification.recipient_id == reporter.id)
    ).one()
    ticket.deleted_at = datetime.now(UTC)
    db_session.commit()
    sign_in(reporter)

    assert client.get("/api/notifications").json()["total"] == 0
    assert client.get("/api/notifications/unread-count").json() == {"count": 0}
    assert client.post(f"/api/notifications/{notification_id}/read").status_code == 404


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/notifications"),
        ("get", "/api/notifications/unread-count"),
        ("post", f"/api/notifications/{uuid4()}/read"),
        ("post", "/api/notifications/read-all"),
    ],
)
def test_notifications_require_a_session(client: TestClient, method: str, path: str) -> None:
    response = getattr(client, method)(path)

    assert (response.status_code, response.json()["error"]) == (401, "not_authenticated")


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"page": 0}, "page"),
        ({"page_size": MAX_PAGE_SIZE + 1}, "page_size"),
        ({"unread_only": "maybe"}, "unread_only"),
    ],
)
def test_invalid_list_parameters_are_rejected(
    client: TestClient, sign_in: SignIn, reporter: User, params: dict[str, Any], field: str
) -> None:
    sign_in(reporter)

    response = client.get("/api/notifications", params=params)

    assert response.status_code == 422
    assert [item["field"] for item in response.json()["fields"]] == [field]


def test_a_malformed_notification_id_is_rejected(
    client: TestClient, sign_in: SignIn, reporter: User
) -> None:
    sign_in(reporter)

    response = client.post("/api/notifications/not-a-uuid/read")

    assert response.status_code == 422


def add_resolve_route(app: FastAPI) -> None:
    """A stand-in for a ticket endpoint: notifies, then commits, or fails before committing."""
    router = APIRouter()

    @router.post(TEST_ROUTE, status_code=204)
    def resolved(
        ticket_id: UUID,
        actor: CurrentUser,
        session: DbSession,
        service: NotificationServiceDep,
        fail: bool = False,
    ) -> None:
        ticket = session.get(Ticket, ticket_id)
        assert ticket is not None
        service.notify(NotificationEvent.RESOLVED, ticket=ticket, actor=actor)
        if fail:
            raise TicketConflictError()
        session.commit()

    app.include_router(router)


@pytest.fixture
def resolve_route(client: TestClient) -> str:
    add_resolve_route(client.app)  # type: ignore[arg-type]
    return TEST_ROUTE


def test_emails_are_sent_after_the_request_commits(
    client: TestClient,
    sign_in: SignIn,
    resolve_route: str,
    email_sender: RecordingEmailSender,
    db_session: Session,
    ticket: Ticket,
    developer: User,
) -> None:
    sign_in(developer)

    response = client.post(resolve_route.format(ticket_id=ticket.id))

    assert response.status_code == 204
    [email] = email_sender.sent
    assert email.to == "reporter@optiminastic.com"
    assert email.subject == "Dev One resolved AVR-1: Payment page crashes"
    assert f"{TEST_FRONTEND_ORIGIN}/tickets/AVR-1" in email.text_body


def test_no_email_is_sent_when_the_request_fails_before_committing(
    client: TestClient,
    sign_in: SignIn,
    resolve_route: str,
    email_sender: RecordingEmailSender,
    db_session: Session,
    ticket: Ticket,
    developer: User,
) -> None:
    sign_in(developer)

    response = client.post(resolve_route.format(ticket_id=ticket.id), params={"fail": "true"})

    assert response.status_code == 409
    assert email_sender.sent == []
    assert db_session.scalars(select(Notification)).all() == []


def test_an_smtp_outage_is_logged_and_never_fails_the_request(
    client: TestClient,
    sign_in: SignIn,
    resolve_route: str,
    email_sender: RecordingEmailSender,
    db_session: Session,
    ticket: Ticket,
    reporter: User,
    developer: User,
    caplog: pytest.LogCaptureFixture,
) -> None:
    email_sender.unavailable = True
    sign_in(developer)

    with caplog.at_level(logging.WARNING):
        response = client.post(resolve_route.format(ticket_id=ticket.id))

    assert response.status_code == 204
    notification_id = db_session.scalars(
        select(Notification.id).where(Notification.recipient_id == reporter.id)
    ).one()
    assert str(notification_id) in caplog.text
    assert "@optiminastic.com" not in caplog.text
    sign_in(reporter)
    assert client.get("/api/notifications/unread-count").json() == {"count": 1}


def test_without_smtp_notifications_still_work_and_no_email_is_attempted(
    settings: Settings,
    migrated_database: Database,
    db_session: Session,
    ticket: Ticket,
    reporter: User,
    developer: User,
) -> None:
    app = create_app(settings, database=migrated_database, google_verifier=FakeGoogleVerifier())
    app.dependency_overrides[get_session] = lambda: db_session
    add_resolve_route(app)

    with TestClient(app, headers={CLIENT_HEADER_NAME: CLIENT_HEADER_VALUE}) as unconfigured:
        sign_in_as(unconfigured, settings, developer)
        response = unconfigured.post(TEST_ROUTE.format(ticket_id=ticket.id))

    assert app.state.email_sender is None
    assert response.status_code == 204
    assert db_session.scalars(
        select(Notification.kind).where(Notification.recipient_id == reporter.id)
    ).all() == ["resolved"]


def test_the_email_sender_is_absent_without_smtp_settings(settings: Settings) -> None:
    app = create_app(settings, google_verifier=FakeGoogleVerifier())

    assert settings.email_configured is False
    assert app.state.email_sender is None


def test_configured_settings_build_the_smtp_sender(settings: Settings) -> None:
    configured = Settings(
        _env_file=None,
        **{**settings.model_dump(), **SMTP_SETTINGS, "email_from": "Raise <raise@localhost>"},
    )

    app = create_app(configured, google_verifier=FakeGoogleVerifier())

    assert isinstance(app.state.email_sender, SmtpEmailSender)
    assert app.state.email_sender.port == 1025


def test_an_injected_sender_wins_over_settings(settings: Settings) -> None:
    sender = RecordingEmailSender()

    app = create_app(settings, google_verifier=FakeGoogleVerifier(), email_sender=sender)

    assert app.state.email_sender is sender
