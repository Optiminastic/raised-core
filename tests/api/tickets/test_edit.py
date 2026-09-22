from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.constants import TICKET_TITLE_MAX_LENGTH
from app.models import Project, User
from tests.api.tickets.conftest import CreateTicket, SignIn
from tests.support.factories import create_project, create_ticket

EDIT_FORBIDDEN = {
    "error": "forbidden",
    "detail": (
        "Only the reporter, the assignee, the project lead, or the tech lead can edit this ticket."
    ),
}
TICKET_CONFLICT = {
    "error": "ticket_conflict",
    "detail": "This ticket was changed by someone else. Refresh and try again.",
}


@pytest.fixture
def ticket(create_ticket_as: CreateTicket, avora: Project, reporter: User) -> dict[str, Any]:
    """AVR-1 reported by `reporter`, assigned to the Avora lead, high priority bug."""
    return create_ticket_as(reporter)


def history_fields(client: TestClient, key: str) -> list[tuple[str, str | None, str | None]]:
    items = client.get(f"/api/tickets/{key}/history").json()["items"]
    return [(item["field"], item["old_value"], item["new_value"]) for item in items]


def test_reporter_edits_title_description_and_type(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], reporter: User
) -> None:
    sign_in(reporter)

    response = client.patch(
        "/api/tickets/avr-1",
        json={
            "title": "  Checkout crashes  ",
            "description": "New steps\n",
            "type": "task",
            "version": 1,
        },
    )

    body = response.json()
    assert response.status_code == 200
    assert (body["title"], body["description"], body["type"]) == (
        "Checkout crashes",
        "New steps",
        "task",
    )
    assert body["version"] == 2
    assert datetime.fromisoformat(body["updated_at"]) > datetime.fromisoformat(ticket["updated_at"])
    assert history_fields(client, "AVR-1")[2:] == [
        ("title", "Payment page crashes on submit", "Checkout crashes"),
        ("description", "Steps to reproduce:\n1. Open checkout\n2. Click Pay", "New steps"),
        ("type", "bug", "task"),
    ]


def test_edit_history_is_attributed_to_the_editor(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], avora_lead: User
) -> None:
    sign_in(avora_lead)
    client.patch("/api/tickets/AVR-1", json={"priority": "urgent", "version": 1})

    entry = client.get("/api/tickets/AVR-1/history").json()["items"][-1]

    assert entry["field"] == "priority"
    assert entry["actor"]["id"] == str(avora_lead.id)
    assert (entry["old_value"], entry["new_value"]) == ("high", "urgent")
    assert entry["old_user"] is None and entry["new_user"] is None


@pytest.mark.parametrize("editor", ["avora_lead", "tech_lead", "developer"])
def test_assignee_project_lead_and_tech_lead_change_the_priority(
    request: pytest.FixtureRequest,
    client: TestClient,
    db_session: Session,
    sign_in: SignIn,
    avora: Project,
    developer: User,
    editor: str,
) -> None:
    created = create_ticket(db_session, project=avora, assignee=developer)
    sign_in(request.getfixturevalue(editor))

    response = client.patch(f"/api/tickets/{created.key}", json={"priority": "low", "version": 1})

    assert response.status_code == 200
    assert response.json()["priority"] == "low"


def test_reporter_cannot_change_the_priority(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], reporter: User
) -> None:
    sign_in(reporter)

    response = client.patch(
        "/api/tickets/AVR-1", json={"title": "Better", "priority": "urgent", "version": 1}
    )

    assert response.status_code == 403
    assert response.json() == {
        "error": "forbidden",
        "detail": "Only the assignee, the project lead, or the tech lead can change the priority.",
    }
    assert client.get("/api/tickets/AVR-1").json()["title"] == "Payment page crashes on submit"


@pytest.mark.parametrize("viewer", ["developer", "outsider", "tensor_lead"])
def test_other_staff_cannot_edit(
    request: pytest.FixtureRequest,
    client: TestClient,
    sign_in: SignIn,
    tensor: Project,
    ticket: dict[str, Any],
    viewer: str,
) -> None:
    sign_in(request.getfixturevalue(viewer))

    response = client.patch("/api/tickets/AVR-1", json={"title": "Mine now", "version": 1})

    assert response.status_code == 403
    assert response.json() == EDIT_FORBIDDEN


def test_stale_version_is_a_conflict_and_changes_nothing(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], reporter: User, avora_lead: User
) -> None:
    sign_in(avora_lead)
    first = client.patch("/api/tickets/AVR-1", json={"priority": "low", "version": 1})
    sign_in(reporter)

    second = client.patch("/api/tickets/AVR-1", json={"title": "Stale edit", "version": 1})

    assert first.status_code == 200
    assert second.status_code == 409
    assert second.json() == TICKET_CONFLICT
    current = client.get("/api/tickets/AVR-1").json()
    assert (current["title"], current["version"]) == ("Payment page crashes on submit", 2)


def test_unchanged_values_write_no_history_and_keep_the_version(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], reporter: User
) -> None:
    sign_in(reporter)

    response = client.patch(
        "/api/tickets/AVR-1", json={"title": ticket["title"], "type": "bug", "version": 1}
    )

    assert response.status_code == 200
    assert response.json()["version"] == 1
    assert [field for field, _, _ in history_fields(client, "AVR-1")] == ["created", "assignee"]


def test_description_can_be_cleared(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], reporter: User
) -> None:
    sign_in(reporter)

    response = client.patch("/api/tickets/AVR-1", json={"description": "  ", "version": 1})

    assert response.json()["description"] == ""


@pytest.mark.parametrize(
    "payload",
    [
        {"version": 1},
        {"title": None, "version": 1},
        {"title": "No version"},
        {"title": "", "version": 1},
        {"title": "T" * (TICKET_TITLE_MAX_LENGTH + 1), "version": 1},
        {"status": "closed", "version": 1},
        {"assignee_id": "5d7e0000-0000-0000-0000-000000000000", "version": 1},
        {"title": "Zero version", "version": 0},
    ],
)
def test_rejects_invalid_payloads(
    client: TestClient,
    sign_in: SignIn,
    ticket: dict[str, Any],
    reporter: User,
    payload: dict[str, Any],
) -> None:
    sign_in(reporter)

    response = client.patch("/api/tickets/AVR-1", json=payload)

    assert response.status_code == 422
    assert response.json()["error"] == "validation_error"


def test_archived_project_tickets_cannot_be_edited(
    client: TestClient, db_session: Session, sign_in: SignIn, avora_lead: User, tech_lead: User
) -> None:
    circle = create_project(db_session, lead=avora_lead, key="CIR", name="Circle", archived=True)
    create_ticket(db_session, project=circle)
    sign_in(tech_lead)

    response = client.patch("/api/tickets/CIR-1", json={"title": "Rename", "version": 1})

    assert response.status_code == 409
    assert response.json()["error"] == "project_archived"


def test_deleted_tickets_cannot_be_edited(
    client: TestClient, db_session: Session, sign_in: SignIn, avora: Project, tech_lead: User
) -> None:
    deleted = create_ticket(db_session, project=avora, deleted=True)
    sign_in(tech_lead)

    response = client.patch(f"/api/tickets/{deleted.key}", json={"title": "Back", "version": 1})

    assert response.status_code == 404
