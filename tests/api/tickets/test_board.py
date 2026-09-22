"""GET /api/projects/{key}/board: columns, card order, limits, filters, and transitions."""

from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.constants import BOARD_CLOSED_VISIBLE_DAYS, BOARD_COLUMN_LIMIT
from app.domain.enums import TicketPriority, TicketStatus
from app.models import Project, Ticket, User
from tests.api.tickets.conftest import USER_SUMMARY_FIELDS, SignIn
from tests.support.factories import create_project, create_ticket

BOARD_FIELDS = {"project", "columns"}
PROJECT_FIELDS = {"id", "key", "name", "archived_at"}
COLUMN_FIELDS = {"id", "name", "statuses", "tickets", "total"}
CARD_FIELDS = {
    "id",
    "key",
    "title",
    "type",
    "priority",
    "status",
    "resolution",
    "assignee",
    "version",
    "updated_at",
    "transitions",
}
COLUMN_DEFINITIONS = [
    ("todo", "To Do", ["open", "reopened"]),
    ("in_progress", "In Progress", ["in_progress"]),
    ("resolved", "Resolved", ["resolved"]),
    ("closed", "Closed", ["closed"]),
]
EMPTY_COLUMNS = {"todo": [], "in_progress": [], "resolved": [], "closed": []}
OPEN_LEAD_ACTIONS = ["start_progress", "resolve", "close"]
IN_PROGRESS_LEAD_ACTIONS = ["stop_progress", "resolve", "close"]
RESOLVED_CONFIRMER_ACTIONS = ["close", "reopen"]


def get_board(
    client: TestClient, key: str = "AVR", params: dict[str, Any] | None = None
) -> dict[str, Any]:
    response = client.get(f"/api/projects/{key}/board", params=params)
    assert response.status_code == 200, response.json()
    return response.json()


def column_keys(board: dict[str, Any]) -> dict[str, list[str]]:
    return {
        column["id"]: [card["key"] for card in column["tickets"]] for column in board["columns"]
    }


def column_totals(board: dict[str, Any]) -> dict[str, int]:
    return {column["id"]: column["total"] for column in board["columns"]}


def card(board: dict[str, Any], key: str) -> dict[str, Any]:
    return next(
        item for column in board["columns"] for item in column["tickets"] if item["key"] == key
    )


def close_ticket_at(db_session: Session, ticket: Ticket, *, days_ago: float) -> None:
    ticket.closed_at = utc_now() - timedelta(days=days_ago)
    db_session.commit()


@pytest.fixture
def workflow_tickets(
    db_session: Session, avora: Project, tensor: Project, reporter: User, developer: User
) -> None:
    """AVR-1 open, AVR-2 reopened, AVR-3 in progress, AVR-4 resolved, AVR-5 closed today,
    AVR-6 deleted; all reported by `reporter` and assigned to `developer`. TNS-1 is elsewhere.
    """
    people = {"reporter": reporter, "assignee": developer}
    for status in (
        TicketStatus.OPEN,
        TicketStatus.REOPENED,
        TicketStatus.IN_PROGRESS,
        TicketStatus.RESOLVED,
        TicketStatus.CLOSED,
    ):
        create_ticket(db_session, project=avora, status=status, **people)
    create_ticket(db_session, project=avora, deleted=True, **people)
    create_ticket(db_session, project=tensor, **people)


def test_requires_a_session(client: TestClient, avora: Project) -> None:
    response = client.get("/api/projects/AVR/board")

    assert response.status_code == 401
    assert response.json()["error"] == "not_authenticated"


def test_unknown_project_is_not_found(client: TestClient, sign_in: SignIn, outsider: User) -> None:
    sign_in(outsider)

    response = client.get("/api/projects/NOPE/board")

    assert response.status_code == 404
    assert response.json() == {"error": "not_found", "detail": "Project not found."}


def test_empty_board_has_four_columns_in_order(
    client: TestClient, sign_in: SignIn, avora: Project, outsider: User
) -> None:
    sign_in(outsider)

    board = get_board(client, key="avr")

    assert set(board) == BOARD_FIELDS
    assert board["project"] == {
        "id": str(avora.id),
        "key": "AVR",
        "name": "Avora",
        "archived_at": None,
    }
    assert [(c["id"], c["name"], c["statuses"]) for c in board["columns"]] == COLUMN_DEFINITIONS
    for column in board["columns"]:
        assert set(column) == COLUMN_FIELDS
        assert (column["tickets"], column["total"]) == ([], 0)


def test_places_tickets_by_status_without_deleted_or_other_projects(
    client: TestClient, sign_in: SignIn, workflow_tickets: None, outsider: User
) -> None:
    sign_in(outsider)

    board = get_board(client)

    assert column_keys(board) == {
        "todo": ["AVR-2", "AVR-1"],
        "in_progress": ["AVR-3"],
        "resolved": ["AVR-4"],
        "closed": ["AVR-5"],
    }
    assert column_totals(board) == {"todo": 2, "in_progress": 1, "resolved": 1, "closed": 1}


def test_cards_use_the_contract_shape(
    client: TestClient, sign_in: SignIn, workflow_tickets: None, developer: User, outsider: User
) -> None:
    sign_in(outsider)

    resolved = card(get_board(client), "AVR-4")

    assert set(resolved) == CARD_FIELDS
    assert set(resolved["assignee"]) == USER_SUMMARY_FIELDS
    assert resolved["assignee"]["id"] == str(developer.id)
    assert resolved["assignee"]["display_name"] == "Dev One"
    assert (resolved["title"], resolved["type"], resolved["priority"]) == (
        "Test ticket",
        "bug",
        "medium",
    )
    assert (resolved["status"], resolved["resolution"], resolved["version"]) == (
        "resolved",
        "fixed",
        1,
    )
    assert resolved["updated_at"].endswith("Z")
    assert resolved["transitions"] == []


def test_orders_cards_by_priority_then_most_recently_updated(
    client: TestClient, db_session: Session, sign_in: SignIn, avora: Project, outsider: User
) -> None:
    for priority in (
        TicketPriority.MEDIUM,
        TicketPriority.URGENT,
        TicketPriority.LOW,
        TicketPriority.MEDIUM,
        TicketPriority.HIGH,
        TicketPriority.URGENT,
    ):
        create_ticket(db_session, project=avora, priority=priority)
    sign_in(outsider)

    assert column_keys(get_board(client))["todo"] == [
        "AVR-6",
        "AVR-2",
        "AVR-5",
        "AVR-4",
        "AVR-1",
        "AVR-3",
    ]


def test_an_update_moves_a_card_ahead_of_its_priority_peers(
    client: TestClient, sign_in: SignIn, db_session: Session, avora: Project, avora_lead: User
) -> None:
    for _ in range(3):
        create_ticket(db_session, project=avora)
    sign_in(avora_lead)
    response = client.patch("/api/tickets/AVR-1", json={"title": "Renamed", "version": 1})
    assert response.status_code == 200

    assert column_keys(get_board(client))["todo"] == ["AVR-1", "AVR-3", "AVR-2"]


def test_each_column_returns_at_most_the_limit_with_the_full_total(
    client: TestClient, db_session: Session, sign_in: SignIn, avora: Project, outsider: User
) -> None:
    create_ticket(db_session, project=avora, priority=TicketPriority.LOW)
    for _ in range(BOARD_COLUMN_LIMIT):
        create_ticket(db_session, project=avora, priority=TicketPriority.HIGH)
    create_ticket(db_session, project=avora, status=TicketStatus.RESOLVED)
    sign_in(outsider)

    board = get_board(client)
    todo = board["columns"][0]

    assert len(todo["tickets"]) == BOARD_COLUMN_LIMIT
    assert todo["total"] == BOARD_COLUMN_LIMIT + 1
    assert "AVR-1" not in column_keys(board)["todo"]
    assert column_totals(board) == {
        "todo": BOARD_COLUMN_LIMIT + 1,
        "in_progress": 0,
        "resolved": 1,
        "closed": 0,
    }


def test_closed_column_shows_only_recently_closed_tickets(
    client: TestClient, db_session: Session, sign_in: SignIn, avora: Project, outsider: User
) -> None:
    recent = create_ticket(db_session, project=avora, status=TicketStatus.CLOSED)
    near_limit = create_ticket(db_session, project=avora, status=TicketStatus.CLOSED)
    expired = create_ticket(db_session, project=avora, status=TicketStatus.CLOSED)
    close_ticket_at(db_session, recent, days_ago=1)
    close_ticket_at(db_session, near_limit, days_ago=BOARD_CLOSED_VISIBLE_DAYS - 0.01)
    close_ticket_at(db_session, expired, days_ago=BOARD_CLOSED_VISIBLE_DAYS + 0.01)
    sign_in(outsider)

    board = get_board(client)

    assert column_keys(board)["closed"] == [near_limit.key, recent.key]
    assert column_totals(board)["closed"] == 2


def test_filters_by_assignee_as_me(
    client: TestClient,
    db_session: Session,
    sign_in: SignIn,
    workflow_tickets: None,
    avora: Project,
    developer: User,
) -> None:
    create_ticket(db_session, project=avora)
    sign_in(developer)

    board = get_board(client, params={"assignee": "ME"})

    assert column_keys(board) == {
        "todo": ["AVR-2", "AVR-1"],
        "in_progress": ["AVR-3"],
        "resolved": ["AVR-4"],
        "closed": ["AVR-5"],
    }
    assert column_totals(board) == {"todo": 2, "in_progress": 1, "resolved": 1, "closed": 1}


def test_filters_by_assignee_id(
    client: TestClient,
    db_session: Session,
    sign_in: SignIn,
    workflow_tickets: None,
    avora: Project,
    avora_lead: User,
    outsider: User,
) -> None:
    create_ticket(db_session, project=avora, status=TicketStatus.IN_PROGRESS)
    sign_in(outsider)

    board = get_board(client, params={"assignee": str(avora_lead.id)})

    assert column_keys(board) == {**EMPTY_COLUMNS, "in_progress": ["AVR-7"]}
    assert column_totals(board) == {"todo": 0, "in_progress": 1, "resolved": 0, "closed": 0}


def test_an_assignee_id_without_tickets_gives_empty_columns(
    client: TestClient, sign_in: SignIn, workflow_tickets: None, outsider: User
) -> None:
    sign_in(outsider)

    board = get_board(client, params={"assignee": str(outsider.id)})

    assert column_keys(board) == EMPTY_COLUMNS
    assert set(column_totals(board).values()) == {0}


@pytest.mark.parametrize("value", ["someone", "", "12345"])
def test_rejects_an_assignee_that_is_not_me_or_an_id(
    client: TestClient, sign_in: SignIn, avora: Project, outsider: User, value: str
) -> None:
    sign_in(outsider)

    response = client.get("/api/projects/AVR/board", params={"assignee": value})

    assert response.status_code == 422
    assert response.json()["error"] == "validation_error"
    assert response.json()["fields"] == [{"field": "assignee", "message": "Use me or a user id."}]


NO_ACTIONS: dict[str, list[str]] = {
    key: [] for key in ("AVR-1", "AVR-2", "AVR-3", "AVR-4", "AVR-5")
}
LEAD_ACTIONS = {
    "AVR-1": OPEN_LEAD_ACTIONS,
    "AVR-2": OPEN_LEAD_ACTIONS,
    "AVR-3": IN_PROGRESS_LEAD_ACTIONS,
    "AVR-4": RESOLVED_CONFIRMER_ACTIONS,
    "AVR-5": ["reopen"],
}


@pytest.mark.parametrize(
    ("viewer", "expected"),
    [
        (
            "reporter",
            {**NO_ACTIONS, "AVR-4": RESOLVED_CONFIRMER_ACTIONS, "AVR-5": ["reopen"]},
        ),
        (
            "developer",
            {
                **NO_ACTIONS,
                "AVR-1": ["start_progress", "resolve"],
                "AVR-2": ["start_progress", "resolve"],
                "AVR-3": ["stop_progress", "resolve"],
            },
        ),
        ("avora_lead", LEAD_ACTIONS),
        ("tech_lead", LEAD_ACTIONS),
        ("tensor_lead", NO_ACTIONS),
        ("outsider", NO_ACTIONS),
    ],
)
def test_transitions_depend_on_the_viewer(
    request: pytest.FixtureRequest,
    client: TestClient,
    sign_in: SignIn,
    workflow_tickets: None,
    viewer: str,
    expected: dict[str, list[str]],
) -> None:
    """Reporter `reporter`, assignee `developer`, project lead `avora_lead`, and others."""
    sign_in(request.getfixturevalue(viewer))

    board = get_board(client)

    transitions = {
        item["key"]: item["transitions"]
        for column in board["columns"]
        for item in column["tickets"]
    }
    assert transitions == expected


def test_archived_projects_show_tickets_without_transitions(
    client: TestClient, db_session: Session, sign_in: SignIn, avora_lead: User, tech_lead: User
) -> None:
    circle = create_project(db_session, lead=avora_lead, key="CIR", name="Circle", archived=True)
    create_ticket(db_session, project=circle)
    create_ticket(db_session, project=circle, status=TicketStatus.RESOLVED)

    for viewer in (avora_lead, tech_lead):
        sign_in(viewer)
        board = get_board(client, key="CIR")

        assert set(board["project"]) == PROJECT_FIELDS
        assert board["project"]["archived_at"].endswith("Z")
        assert column_keys(board) == {**EMPTY_COLUMNS, "todo": ["CIR-1"], "resolved": ["CIR-2"]}
        assert all(
            item["transitions"] == [] for column in board["columns"] for item in column["tickets"]
        )
