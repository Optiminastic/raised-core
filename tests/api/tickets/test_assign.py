from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.enums import UserStatus
from app.models import Project, User
from tests.api.tickets.conftest import CreateTicket, SignIn
from tests.support.factories import create_project, create_ticket, create_user


@pytest.fixture
def ticket(create_ticket_as: CreateTicket, avora: Project, reporter: User) -> dict[str, Any]:
    """AVR-1 reported by `reporter` and assigned to the Avora lead; two watchers."""
    return create_ticket_as(reporter)


def assign(client: TestClient, user: User, *, version: int = 1, key: str = "AVR-1") -> Any:
    return client.put(
        f"/api/tickets/{key}/assignee", json={"assignee_id": str(user.id), "version": version}
    )


def member_ids(client: TestClient, key: str) -> set[str]:
    items = client.get(f"/api/projects/{key}/members").json()["items"]
    return {item["user"]["id"] for item in items}


def test_project_lead_assigns_a_member(
    client: TestClient,
    sign_in: SignIn,
    ticket: dict[str, Any],
    avora_lead: User,
    developer: User,
) -> None:
    sign_in(avora_lead)

    response = assign(client, developer)

    body = response.json()
    assert response.status_code == 200
    assert body["assignee"]["id"] == str(developer.id)
    assert body["version"] == 2
    assert body["watcher_count"] == 3
    entry = client.get("/api/tickets/AVR-1/history").json()["items"][-1]
    assert entry["field"] == "assignee"
    assert entry["actor"]["id"] == str(avora_lead.id)
    assert (entry["old_value"], entry["new_value"]) == (str(avora_lead.id), str(developer.id))
    assert entry["old_user"]["display_name"] == "Avora Lead"
    assert entry["new_user"]["display_name"] == "Dev One"


def test_new_assignee_can_work_the_ticket(
    client: TestClient,
    sign_in: SignIn,
    ticket: dict[str, Any],
    avora_lead: User,
    developer: User,
) -> None:
    sign_in(avora_lead)
    assign(client, developer)
    sign_in(developer)

    permissions = client.get("/api/tickets/AVR-1").json()["permissions"]

    assert permissions["transitions"] == ["start_progress", "resolve"]
    assert permissions["can_change_priority"] is True


def test_project_lead_cannot_assign_someone_outside_the_project(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], avora_lead: User, outsider: User
) -> None:
    sign_in(avora_lead)

    response = assign(client, outsider)

    assert response.status_code == 422
    assert response.json()["fields"] == [
        {"field": "assignee_id", "message": "Choose a member of this project."}
    ]


def test_lead_of_another_project_cannot_reassign(
    client: TestClient,
    sign_in: SignIn,
    tensor: Project,
    ticket: dict[str, Any],
    tensor_lead: User,
    developer: User,
) -> None:
    sign_in(tensor_lead)

    response = assign(client, developer)

    assert response.status_code == 403
    assert response.json() == {
        "error": "forbidden",
        "detail": "Only the project lead or the tech lead can assign this ticket.",
    }


@pytest.mark.parametrize("viewer", ["reporter", "developer"])
def test_reporter_and_assignee_cannot_reassign(
    request: pytest.FixtureRequest,
    client: TestClient,
    db_session: Session,
    sign_in: SignIn,
    avora: Project,
    reporter: User,
    developer: User,
    viewer: str,
) -> None:
    create_ticket(db_session, project=avora, reporter=reporter, assignee=developer)
    sign_in(request.getfixturevalue(viewer))

    response = assign(client, reporter)

    assert response.status_code == 403


def test_tech_lead_assigns_a_non_member_who_joins_the_project(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], tech_lead: User, outsider: User
) -> None:
    sign_in(tech_lead)

    response = assign(client, outsider)

    assert response.status_code == 200
    assert response.json()["assignee"]["id"] == str(outsider.id)
    assert str(outsider.id) in member_ids(client, "AVR")


def test_tech_lead_assigns_an_invited_user(
    client: TestClient,
    db_session: Session,
    sign_in: SignIn,
    ticket: dict[str, Any],
    tech_lead: User,
) -> None:
    invited = create_user(db_session, status=UserStatus.INVITED)
    sign_in(tech_lead)

    response = assign(client, invited)

    assert response.status_code == 200
    assert response.json()["assignee"]["status"] == "invited"


@pytest.mark.parametrize("assigner", ["avora_lead", "tech_lead"])
def test_deactivated_users_cannot_be_assigned(
    request: pytest.FixtureRequest,
    client: TestClient,
    db_session: Session,
    sign_in: SignIn,
    avora: Project,
    ticket: dict[str, Any],
    assigner: str,
) -> None:
    deactivated = create_user(db_session, status=UserStatus.DEACTIVATED)
    create_project(db_session, lead=create_user(db_session), members=[deactivated])
    sign_in(request.getfixturevalue(assigner))

    response = assign(client, deactivated)

    assert response.status_code == 422
    assert response.json()["fields"] == [
        {"field": "assignee_id", "message": "This user is deactivated."}
    ]


def test_unknown_users_cannot_be_assigned(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], tech_lead: User
) -> None:
    sign_in(tech_lead)

    response = client.put(
        "/api/tickets/AVR-1/assignee", json={"assignee_id": str(uuid4()), "version": 1}
    )

    assert response.status_code == 422
    assert response.json()["fields"] == [{"field": "assignee_id", "message": "User not found."}]


def test_stale_version_is_a_conflict(
    client: TestClient,
    sign_in: SignIn,
    ticket: dict[str, Any],
    avora_lead: User,
    developer: User,
    tech_lead: User,
) -> None:
    sign_in(avora_lead)
    assign(client, developer)
    sign_in(tech_lead)

    response = assign(client, avora_lead, version=1)

    assert response.status_code == 409
    assert response.json()["error"] == "ticket_conflict"


def test_assigning_the_current_assignee_changes_nothing(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], avora_lead: User
) -> None:
    sign_in(avora_lead)

    response = assign(client, avora_lead)

    assert response.status_code == 200
    assert response.json()["version"] == 1
    assert len(client.get("/api/tickets/AVR-1/history").json()["items"]) == 2


def test_archived_project_tickets_cannot_be_reassigned(
    client: TestClient, db_session: Session, sign_in: SignIn, avora_lead: User, tech_lead: User
) -> None:
    circle = create_project(db_session, lead=avora_lead, key="CIR", name="Circle", archived=True)
    create_ticket(db_session, project=circle)
    sign_in(tech_lead)

    response = assign(client, tech_lead, key="CIR-1")

    assert response.status_code == 409
    assert response.json()["error"] == "project_archived"


@pytest.mark.parametrize(
    "payload", [{"version": 1}, {"assignee_id": "not-a-uuid", "version": 1}, {"assignee_id": None}]
)
def test_rejects_invalid_payloads(
    client: TestClient,
    sign_in: SignIn,
    ticket: dict[str, Any],
    tech_lead: User,
    payload: dict[str, Any],
) -> None:
    sign_in(tech_lead)

    response = client.put("/api/tickets/AVR-1/assignee", json=payload)

    assert response.status_code == 422
