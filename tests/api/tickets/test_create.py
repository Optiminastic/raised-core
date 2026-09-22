from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.constants import TICKET_DESCRIPTION_MAX_LENGTH, TICKET_TITLE_MAX_LENGTH
from app.models import Project, User
from tests.api.tickets.conftest import (
    TICKET_DETAIL_FIELDS,
    USER_SUMMARY_FIELDS,
    CreateTicket,
    SignIn,
    ticket_payload,
)
from tests.support.factories import create_project


def test_requires_a_session(client: TestClient, avora: Project) -> None:
    assert client.post("/api/tickets", json=ticket_payload()).status_code == 401


def test_staff_member_creates_a_ticket_assigned_to_the_project_lead(
    client: TestClient, sign_in: SignIn, avora: Project, avora_lead: User, reporter: User
) -> None:
    sign_in(reporter)

    response = client.post(
        "/api/tickets",
        json=ticket_payload(title="  Payment page crashes on submit  ", project_key="avr"),
    )

    body = response.json()
    assert response.status_code == 201
    assert set(body) == TICKET_DETAIL_FIELDS
    assert body["key"] == "AVR-1"
    assert body["project"] == {"id": str(avora.id), "key": "AVR", "name": "Avora"}
    assert body["title"] == "Payment page crashes on submit"
    assert body["description"] == "Steps to reproduce:\n1. Open checkout\n2. Click Pay"
    assert (body["type"], body["priority"], body["status"]) == ("bug", "high", "open")
    assert body["resolution"] is None
    assert set(body["reporter"]) == USER_SUMMARY_FIELDS
    assert body["reporter"]["id"] == str(reporter.id)
    assert body["assignee"]["id"] == str(avora_lead.id)
    assert body["watcher_count"] == 2
    assert body["is_watching"] is True
    assert body["comment_count"] == 0
    assert body["version"] == 1
    assert body["created_at"].endswith("Z")
    assert body["updated_at"].endswith("Z")
    assert body["resolved_at"] is None
    assert body["closed_at"] is None
    assert body["permissions"] == {
        "can_edit": True,
        "can_change_priority": False,
        "can_assign": False,
        "can_comment": True,
        "can_attach": True,
        "can_delete": False,
        "transitions": [],
    }


def test_priority_defaults_to_medium_and_description_to_empty(
    client: TestClient, sign_in: SignIn, avora: Project, reporter: User
) -> None:
    sign_in(reporter)
    payload = {"project_key": "AVR", "title": "Question", "type": "question"}

    body = client.post("/api/tickets", json=payload).json()

    assert body["priority"] == "medium"
    assert body["description"] == ""


def test_trailing_whitespace_is_trimmed_from_the_description(
    create_ticket_as: CreateTicket, avora: Project, reporter: User
) -> None:
    body = create_ticket_as(reporter, description="    code block\n\n  ")

    assert body["description"] == "    code block"


def test_numbers_are_consecutive_per_project(
    create_ticket_as: CreateTicket, avora: Project, tensor: Project, reporter: User
) -> None:
    keys = [
        create_ticket_as(reporter)["key"],
        create_ticket_as(reporter, project_key="TNS")["key"],
        create_ticket_as(reporter)["key"],
    ]

    assert keys == ["AVR-1", "TNS-1", "AVR-2"]


def test_numbers_are_never_reused_after_a_delete(
    client: TestClient,
    sign_in: SignIn,
    create_ticket_as: CreateTicket,
    avora: Project,
    reporter: User,
    tech_lead: User,
) -> None:
    create_ticket_as(reporter)
    sign_in(tech_lead)
    assert client.delete("/api/tickets/AVR-1").status_code == 204

    assert create_ticket_as(reporter)["key"] == "AVR-2"


def test_creation_history_records_the_reporter_and_the_system_assignment(
    client: TestClient,
    create_ticket_as: CreateTicket,
    avora: Project,
    avora_lead: User,
    reporter: User,
) -> None:
    create_ticket_as(reporter)

    entries = client.get("/api/tickets/AVR-1/history").json()["items"]

    assert [entry["field"] for entry in entries] == ["created", "assignee"]
    assert entries[0]["actor"]["id"] == str(reporter.id)
    assert entries[1]["actor"] is None
    assert (entries[1]["old_value"], entries[1]["new_value"]) == (None, str(avora_lead.id))
    assert entries[1]["new_user"]["id"] == str(avora_lead.id)


def test_lead_reporting_in_their_own_project_is_assigned_and_watches_once(
    create_ticket_as: CreateTicket, avora: Project, avora_lead: User
) -> None:
    body = create_ticket_as(avora_lead)

    assert body["assignee"]["id"] == str(avora_lead.id)
    assert body["reporter"]["id"] == str(avora_lead.id)
    assert body["watcher_count"] == 1
    assert body["permissions"]["transitions"] == ["start_progress", "resolve", "close"]


def test_invited_lead_is_assigned(
    client: TestClient, db_session: Session, sign_in: SignIn, reporter: User, tech_lead: User
) -> None:
    sign_in(tech_lead)
    invited = client.post("/api/users", json={"email": "later@optiminastic.com"}).json()
    client.post("/api/projects", json={"key": "SIG", "name": "Signalor", "lead_id": invited["id"]})
    sign_in(reporter)

    response = client.post("/api/tickets", json=ticket_payload(project_key="SIG"))

    assert response.status_code == 201
    assert response.json()["assignee"]["status"] == "invited"


def test_unknown_project_is_a_validation_error(
    client: TestClient, sign_in: SignIn, reporter: User
) -> None:
    sign_in(reporter)

    response = client.post("/api/tickets", json=ticket_payload(project_key="NOPE"))

    assert response.status_code == 422
    assert response.json()["fields"] == [{"field": "project_key", "message": "Project not found."}]


def test_archived_project_rejects_new_tickets(
    client: TestClient, db_session: Session, sign_in: SignIn, avora_lead: User, tech_lead: User
) -> None:
    create_project(db_session, lead=avora_lead, key="CIR", name="Circle", archived=True)
    sign_in(tech_lead)

    response = client.post("/api/tickets", json=ticket_payload(project_key="CIR"))

    assert response.status_code == 409
    assert response.json() == {
        "error": "project_archived",
        "detail": "This project is archived. Restore it first.",
    }


@pytest.mark.parametrize(
    "overrides",
    [
        {"title": "   "},
        {"title": "T" * (TICKET_TITLE_MAX_LENGTH + 1)},
        {"description": "D" * (TICKET_DESCRIPTION_MAX_LENGTH + 1)},
        {"type": "epic"},
        {"type": None},
        {"priority": "critical"},
        {"project_key": ""},
        {"status": "closed"},
        {"assignee_id": "5d7e0000-0000-0000-0000-000000000000"},
    ],
)
def test_rejects_invalid_payloads(
    client: TestClient,
    sign_in: SignIn,
    avora: Project,
    reporter: User,
    overrides: dict[str, Any],
) -> None:
    sign_in(reporter)

    response = client.post("/api/tickets", json=ticket_payload(**overrides))

    assert response.status_code == 422
    assert response.json()["error"] == "validation_error"


def test_title_at_the_length_limit_is_accepted(
    create_ticket_as: CreateTicket, avora: Project, reporter: User
) -> None:
    body = create_ticket_as(reporter, title="T" * TICKET_TITLE_MAX_LENGTH)

    assert len(body["title"]) == TICKET_TITLE_MAX_LENGTH
