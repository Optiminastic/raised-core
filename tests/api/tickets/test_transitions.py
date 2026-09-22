from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.enums import TicketStatus, UserStatus
from app.models import Project, User
from tests.api.tickets.conftest import CreateTicket, SignIn
from tests.support.factories import create_project, create_ticket, create_user


@pytest.fixture
def ticket(
    client: TestClient,
    sign_in: SignIn,
    create_ticket_as: CreateTicket,
    avora: Project,
    reporter: User,
    avora_lead: User,
    developer: User,
) -> dict[str, Any]:
    """AVR-1 reported by `reporter`, assigned by the lead to `developer` (version 2)."""
    create_ticket_as(reporter)
    sign_in(avora_lead)
    response = client.put(
        "/api/tickets/AVR-1/assignee", json={"assignee_id": str(developer.id), "version": 1}
    )
    assert response.status_code == 200
    return response.json()


def transition(client: TestClient, action: str, version: int, **extra: Any) -> Any:
    return client.post(
        "/api/tickets/AVR-1/transitions", json={"action": action, "version": version, **extra}
    )


def comment_bodies(client: TestClient) -> list[tuple[str, str]]:
    items = client.get("/api/tickets/AVR-1/comments").json()["items"]
    return [(item["author"]["display_name"], item["body"]) for item in items]


def test_happy_path_from_open_to_closed(
    client: TestClient,
    sign_in: SignIn,
    ticket: dict[str, Any],
    developer: User,
    reporter: User,
) -> None:
    sign_in(developer)
    started = transition(client, "start_progress", 2)
    resolved = transition(
        client, "resolve", 3, resolution="fixed", comment="Fixed null check in checkout handler."
    )
    sign_in(reporter)
    reporter_view = client.get("/api/tickets/AVR-1").json()
    closed = transition(client, "close", 4)

    assert started.status_code == 200
    assert started.json()["status"] == "in_progress"
    assert started.json()["permissions"]["transitions"] == ["stop_progress", "resolve"]
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["resolution"] == "fixed"
    assert resolved.json()["resolved_at"].endswith("Z")
    assert reporter_view["permissions"]["transitions"] == ["close", "reopen"]
    body = closed.json()
    assert closed.status_code == 200
    assert (body["status"], body["resolution"], body["version"]) == ("closed", "fixed", 5)
    assert body["closed_at"].endswith("Z")
    assert body["resolved_at"] == resolved.json()["resolved_at"]
    assert body["comment_count"] == 1
    assert comment_bodies(client) == [("Dev One", "Fixed null check in checkout handler.")]
    history = client.get("/api/tickets/AVR-1/history").json()["items"]
    assert [(item["field"], item["old_value"], item["new_value"]) for item in history[3:]] == [
        ("status", "open", "in_progress"),
        ("status", "in_progress", "resolved"),
        ("resolution", None, "fixed"),
        ("status", "resolved", "closed"),
    ]
    assert history[-1]["actor"]["id"] == str(reporter.id)


def test_reporter_reopens_with_a_comment_and_the_assignee_is_kept(
    client: TestClient,
    sign_in: SignIn,
    ticket: dict[str, Any],
    developer: User,
    reporter: User,
) -> None:
    sign_in(developer)
    transition(client, "resolve", 2, resolution="fixed")
    sign_in(reporter)
    transition(client, "close", 3)

    response = transition(client, "reopen", 4, comment="  Still broken on Safari. ")

    body = response.json()
    assert response.status_code == 200
    assert (body["status"], body["resolution"]) == ("reopened", None)
    assert (body["resolved_at"], body["closed_at"]) == (None, None)
    assert body["assignee"]["id"] == str(developer.id)
    assert comment_bodies(client) == [("Reporter", "Still broken on Safari.")]


@pytest.mark.parametrize("extra", [{}, {"comment": "   "}])
def test_reopen_requires_a_comment(
    client: TestClient,
    db_session: Session,
    sign_in: SignIn,
    avora: Project,
    reporter: User,
    extra: dict[str, Any],
) -> None:
    create_ticket(db_session, project=avora, reporter=reporter, status=TicketStatus.RESOLVED)
    sign_in(reporter)

    response = transition(client, "reopen", 1, **extra)

    assert response.status_code == 422
    assert [item["field"] for item in response.json()["fields"]] == ["comment"]


@pytest.mark.parametrize("action", ["resolve", "close"])
def test_resolving_or_closing_an_unresolved_ticket_requires_a_resolution(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], avora_lead: User, action: str
) -> None:
    sign_in(avora_lead)

    response = transition(client, action, 2)

    assert response.status_code == 422
    assert response.json()["fields"] == [{"field": "resolution", "message": "Choose a resolution."}]


@pytest.mark.parametrize("closer", ["avora_lead", "tech_lead"])
def test_resolved_ticket_of_a_deactivated_reporter_can_still_be_closed(
    request: pytest.FixtureRequest,
    client: TestClient,
    db_session: Session,
    sign_in: SignIn,
    avora: Project,
    closer: str,
) -> None:
    gone = create_user(db_session, status=UserStatus.DEACTIVATED)
    create_ticket(db_session, project=avora, reporter=gone, status=TicketStatus.RESOLVED)
    sign_in(request.getfixturevalue(closer))

    response = transition(client, "close", 1)

    assert response.status_code == 200
    assert (response.json()["status"], response.json()["resolution"]) == ("closed", "fixed")


def test_lead_closes_an_open_ticket_with_a_resolution(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], avora_lead: User
) -> None:
    sign_in(avora_lead)

    response = transition(client, "close", 2, resolution="duplicate")

    body = response.json()
    assert (body["status"], body["resolution"]) == ("closed", "duplicate")
    assert body["resolved_at"] is None
    assert body["closed_at"].endswith("Z")


def test_reporter_cannot_start_progress(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], reporter: User
) -> None:
    sign_in(reporter)

    response = transition(client, "start_progress", 2)

    assert response.status_code == 403
    assert response.json()["error"] == "forbidden"


def test_assignee_cannot_close_an_open_ticket(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], developer: User
) -> None:
    sign_in(developer)

    response = transition(client, "close", 2, resolution="done")

    assert response.status_code == 403


def test_stale_page_action_that_no_longer_applies_is_an_invalid_transition(
    client: TestClient, db_session: Session, sign_in: SignIn, avora: Project, tech_lead: User
) -> None:
    create_ticket(db_session, project=avora, status=TicketStatus.CLOSED)
    sign_in(tech_lead)

    response = transition(client, "close", 7)

    assert response.status_code == 409
    assert response.json() == {
        "error": "invalid_transition",
        "detail": "This action is not available for this ticket. Refresh and try again.",
    }


def test_concurrent_transitions_report_a_conflict_to_the_second_request(
    client: TestClient,
    sign_in: SignIn,
    ticket: dict[str, Any],
    developer: User,
    avora_lead: User,
) -> None:
    sign_in(developer)
    first = transition(client, "start_progress", 2)
    sign_in(avora_lead)

    second = transition(client, "resolve", 2, resolution="fixed")

    assert first.status_code == 200
    assert second.status_code == 409
    assert second.json()["error"] == "ticket_conflict"
    assert client.get("/api/tickets/AVR-1").json()["status"] == "in_progress"


def test_a_transition_comment_makes_the_actor_a_watcher(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], tech_lead: User
) -> None:
    sign_in(tech_lead)

    response = transition(client, "resolve", 2, resolution="done", comment="Handled.")

    assert response.json()["is_watching"] is True
    assert response.json()["watcher_count"] == 4


def test_archived_project_tickets_cannot_transition(
    client: TestClient, db_session: Session, sign_in: SignIn, avora_lead: User, tech_lead: User
) -> None:
    circle = create_project(db_session, lead=avora_lead, key="CIR", name="Circle", archived=True)
    create_ticket(db_session, project=circle)
    sign_in(tech_lead)

    response = client.post(
        "/api/tickets/CIR-1/transitions", json={"action": "start_progress", "version": 1}
    )

    assert response.status_code == 409
    assert response.json()["error"] == "project_archived"


@pytest.mark.parametrize(
    "payload",
    [
        {"action": "finish", "version": 2},
        {"action": "start_progress"},
        {"action": "resolve", "resolution": "solved", "version": 2},
        {"action": "start_progress", "version": 2, "assignee_id": None},
    ],
)
def test_rejects_invalid_payloads(
    client: TestClient,
    sign_in: SignIn,
    ticket: dict[str, Any],
    developer: User,
    payload: dict[str, Any],
) -> None:
    sign_in(developer)

    response = client.post("/api/tickets/AVR-1/transitions", json=payload)

    assert response.status_code == 422
