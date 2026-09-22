import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.enums import TicketStatus
from app.models import Project, User
from tests.api.tickets.conftest import NO_PERMISSIONS, SignIn
from tests.support.factories import create_project, create_ticket


@pytest.fixture
def assigned_ticket(db_session: Session, avora: Project, reporter: User, developer: User) -> str:
    """AVR-1: reported by `reporter`, assigned to `developer`, open."""
    ticket = create_ticket(db_session, project=avora, reporter=reporter, assignee=developer)
    return ticket.key


def test_requires_a_session(client: TestClient, assigned_ticket: str) -> None:
    assert client.get(f"/api/tickets/{assigned_ticket}").status_code == 401


def test_finds_a_ticket_by_key_ignoring_case(
    client: TestClient, sign_in: SignIn, assigned_ticket: str, outsider: User
) -> None:
    sign_in(outsider)

    response = client.get("/api/tickets/avr-1")

    assert response.status_code == 200
    assert response.json()["key"] == "AVR-1"
    assert response.json()["is_watching"] is False
    assert response.json()["watcher_count"] == 0


@pytest.mark.parametrize("key", ["AVR", "AVR-", "AVR-x", "1AB-1", "AVR-0", "A-1", "AVR-99"])
def test_unknown_or_malformed_keys_are_not_found(
    client: TestClient, sign_in: SignIn, assigned_ticket: str, outsider: User, key: str
) -> None:
    sign_in(outsider)

    response = client.get(f"/api/tickets/{key}")

    assert response.status_code == 404
    assert response.json() == {"error": "not_found", "detail": "Ticket not found."}


def test_deleted_tickets_are_not_found(
    client: TestClient, db_session: Session, sign_in: SignIn, avora: Project, tech_lead: User
) -> None:
    ticket = create_ticket(db_session, project=avora, deleted=True)
    sign_in(tech_lead)

    response = client.get(f"/api/tickets/{ticket.key}")

    assert response.status_code == 404


ALL_OPEN_ACTIONS = ["start_progress", "resolve", "close"]


@pytest.mark.parametrize(
    ("viewer", "expected"),
    [
        (
            "reporter",
            {"can_edit": True, "can_change_priority": False, "can_assign": False},
        ),
        (
            "developer",
            {"can_edit": True, "can_change_priority": True, "can_assign": False},
        ),
        (
            "avora_lead",
            {"can_edit": True, "can_change_priority": True, "can_assign": True},
        ),
        (
            "tensor_lead",
            {"can_edit": False, "can_change_priority": False, "can_assign": False},
        ),
        (
            "outsider",
            {"can_edit": False, "can_change_priority": False, "can_assign": False},
        ),
        (
            "tech_lead",
            {"can_edit": True, "can_change_priority": True, "can_assign": True},
        ),
    ],
)
def test_permissions_depend_on_the_viewer(
    request: pytest.FixtureRequest,
    client: TestClient,
    sign_in: SignIn,
    tensor: Project,
    assigned_ticket: str,
    viewer: str,
    expected: dict[str, bool],
) -> None:
    sign_in(request.getfixturevalue(viewer))
    transitions = {
        "reporter": [],
        "developer": ["start_progress", "resolve"],
        "avora_lead": ALL_OPEN_ACTIONS,
        "tensor_lead": [],
        "outsider": [],
        "tech_lead": ALL_OPEN_ACTIONS,
    }[viewer]

    permissions = client.get(f"/api/tickets/{assigned_ticket}").json()["permissions"]

    assert permissions == {
        **expected,
        "can_comment": True,
        "can_attach": True,
        "can_delete": viewer == "tech_lead",
        "transitions": transitions,
    }


def test_reporter_sees_close_and_reopen_on_a_resolved_ticket(
    client: TestClient, db_session: Session, sign_in: SignIn, avora: Project, reporter: User
) -> None:
    ticket = create_ticket(
        db_session, project=avora, reporter=reporter, status=TicketStatus.RESOLVED
    )
    sign_in(reporter)

    body = client.get(f"/api/tickets/{ticket.key}").json()

    assert body["permissions"]["transitions"] == ["close", "reopen"]
    assert body["resolution"] == "fixed"
    assert body["resolved_at"].endswith("Z")


def test_archived_project_tickets_are_visible_but_read_only(
    client: TestClient, db_session: Session, sign_in: SignIn, avora_lead: User, tech_lead: User
) -> None:
    circle = create_project(db_session, lead=avora_lead, key="CIR", name="Circle", archived=True)
    ticket = create_ticket(db_session, project=circle)
    sign_in(tech_lead)

    response = client.get(f"/api/tickets/{ticket.key}")

    assert response.status_code == 200
    assert response.json()["permissions"] == NO_PERMISSIONS
