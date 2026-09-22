from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.constants import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from app.domain.enums import TicketPriority, TicketStatus, TicketType
from app.models import Project, User
from tests.api.tickets.conftest import (
    TICKET_SUMMARY_FIELDS,
    USER_SUMMARY_FIELDS,
    SignIn,
)
from tests.support.factories import create_project, create_ticket

# Newest first, which is the default order (updated_at descending).
DEFAULT_ORDER = ["AVR-4", "TNS-1", "AVR-3", "AVR-2", "AVR-1"]


@pytest.fixture
def catalog(
    db_session: Session,
    avora: Project,
    tensor: Project,
    avora_lead: User,
    developer: User,
    reporter: User,
    outsider: User,
) -> None:
    """Tickets written oldest first; TNS-2 is deleted and never listed."""
    create_ticket(
        db_session,
        project=avora,
        title="Checkout crash",
        description="Pay button fails",
        type=TicketType.BUG,
        priority=TicketPriority.URGENT,
        reporter=reporter,
        assignee=developer,
        watchers=[outsider],
    )
    create_ticket(
        db_session,
        project=avora,
        title="Add dark mode",
        description="Users asked for a 100% dark UI",
        type=TicketType.FEATURE,
        priority=TicketPriority.LOW,
        status=TicketStatus.IN_PROGRESS,
        reporter=outsider,
    )
    create_ticket(
        db_session,
        project=avora,
        title="Export CSV",
        description="Needs UTF-8 support",
        type=TicketType.TASK,
        status=TicketStatus.RESOLVED,
        reporter=reporter,
        assignee=developer,
    )
    create_ticket(
        db_session,
        project=tensor,
        title="Crash on login",
        type=TicketType.BUG,
        priority=TicketPriority.HIGH,
        status=TicketStatus.REOPENED,
        reporter=developer,
    )
    create_ticket(db_session, project=tensor, title="Checkout crash again", deleted=True)
    create_ticket(
        db_session,
        project=avora,
        title="Question about limits",
        description="Related to AVR-1",
        type=TicketType.QUESTION,
        status=TicketStatus.CLOSED,
    )


def list_keys(client: TestClient, params: dict[str, Any] | None = None) -> list[str]:
    response = client.get("/api/tickets", params=params)
    assert response.status_code == 200, response.json()
    return [item["key"] for item in response.json()["items"]]


def test_requires_a_session(client: TestClient) -> None:
    assert client.get("/api/tickets").status_code == 401


def test_lists_summaries_newest_first_without_deleted_tickets(
    client: TestClient, sign_in: SignIn, catalog: None, avora: Project, outsider: User
) -> None:
    sign_in(outsider)

    body = client.get("/api/tickets").json()

    assert [item["key"] for item in body["items"]] == DEFAULT_ORDER
    assert (body["total"], body["page"], body["page_size"]) == (5, 1, DEFAULT_PAGE_SIZE)
    last = body["items"][-1]
    assert set(last) == TICKET_SUMMARY_FIELDS
    assert last["project"] == {"id": str(avora.id), "key": "AVR", "name": "Avora"}
    assert set(last["reporter"]) == USER_SUMMARY_FIELDS
    assert set(last["assignee"]) == USER_SUMMARY_FIELDS
    assert last["resolution"] is None
    assert body["items"][0]["resolution"] == "fixed"
    assert body["items"][0]["resolved_at"].endswith("Z")


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"project": "avr"}, ["AVR-4", "AVR-3", "AVR-2", "AVR-1"]),
        ({"project": ["AVR", "TNS"]}, DEFAULT_ORDER),
        ({"project": "NOPE"}, []),
        ({"status": ["open", "reopened"]}, ["TNS-1", "AVR-1"]),
        ({"type": "bug"}, ["TNS-1", "AVR-1"]),
        ({"type": ["feature", "question"]}, ["AVR-4", "AVR-2"]),
        ({"priority": "medium"}, ["AVR-4", "AVR-3"]),
        ({"priority": ["urgent", "high"]}, ["TNS-1", "AVR-1"]),
        ({"project": "AVR", "status": "open", "type": "bug"}, ["AVR-1"]),
    ],
)
def test_filters_by_project_status_type_and_priority(
    client: TestClient,
    sign_in: SignIn,
    catalog: None,
    outsider: User,
    params: dict[str, Any],
    expected: list[str],
) -> None:
    sign_in(outsider)

    assert list_keys(client, params) == expected


def test_filters_by_assignee_and_reporter_as_me(
    client: TestClient, sign_in: SignIn, catalog: None, developer: User, reporter: User
) -> None:
    sign_in(developer)
    assigned = list_keys(client, {"assignee": "me"})
    sign_in(reporter)
    reported = list_keys(client, {"reporter": "me"})

    assert assigned == ["AVR-3", "AVR-1"]
    assert reported == ["AVR-3", "AVR-1"]


def test_filters_by_assignee_and_reporter_ids(
    client: TestClient,
    sign_in: SignIn,
    catalog: None,
    avora_lead: User,
    developer: User,
    outsider: User,
) -> None:
    sign_in(outsider)

    assert list_keys(client, {"assignee": str(avora_lead.id)}) == ["AVR-4", "AVR-2"]
    assert list_keys(client, {"reporter": str(developer.id)}) == ["TNS-1"]


@pytest.mark.parametrize("name", ["assignee", "reporter"])
def test_rejects_a_person_filter_that_is_not_me_or_an_id(
    client: TestClient, sign_in: SignIn, outsider: User, name: str
) -> None:
    sign_in(outsider)

    response = client.get("/api/tickets", params={name: "someone"})

    assert response.status_code == 422
    assert response.json()["fields"] == [{"field": name, "message": "Use me or a user id."}]


def test_filters_to_watched_tickets(
    client: TestClient, sign_in: SignIn, catalog: None, outsider: User
) -> None:
    sign_in(outsider)

    assert list_keys(client, {"watching": "true"}) == ["AVR-1"]
    assert list_keys(client, {"watching": "false"}) == DEFAULT_ORDER


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("avr-3", ["AVR-3"]),
        ("  AVR-2 ", ["AVR-2"]),
        ("avr-1", ["AVR-1", "AVR-4"]),
        ("CRASH", ["TNS-1", "AVR-1"]),
        ("pay button", ["AVR-1"]),
        ("100%", ["AVR-2"]),
        ("%", ["AVR-2"]),
        ("_", []),
        ("utf-8", ["AVR-3"]),
        ("avr-99", []),
        ("nothing like this", []),
    ],
)
def test_search_matches_a_key_exactly_or_title_and_description_text(
    client: TestClient,
    sign_in: SignIn,
    catalog: None,
    outsider: User,
    query: str,
    expected: list[str],
) -> None:
    sign_in(outsider)

    assert list_keys(client, {"q": query}) == expected


def test_an_exact_key_match_comes_first_whatever_the_sort(
    client: TestClient, sign_in: SignIn, catalog: None, outsider: User
) -> None:
    sign_in(outsider)

    keys = list_keys(client, {"q": "AVR-1", "sort": "created_at", "order": "desc"})

    assert keys == ["AVR-1", "AVR-4"]


@pytest.mark.parametrize(
    ("sort", "order", "expected"),
    [
        ("created_at", "asc", ["AVR-1", "AVR-2", "AVR-3", "TNS-1", "AVR-4"]),
        ("created_at", "desc", DEFAULT_ORDER),
        ("updated_at", "asc", ["AVR-1", "AVR-2", "AVR-3", "TNS-1", "AVR-4"]),
        ("priority", "asc", ["AVR-1", "TNS-1", "AVR-4", "AVR-3", "AVR-2"]),
        ("priority", "desc", ["AVR-2", "AVR-4", "AVR-3", "TNS-1", "AVR-1"]),
        ("status", "asc", ["AVR-1", "TNS-1", "AVR-2", "AVR-3", "AVR-4"]),
        ("status", "desc", ["AVR-4", "AVR-3", "AVR-2", "TNS-1", "AVR-1"]),
    ],
)
def test_sorts(
    client: TestClient,
    sign_in: SignIn,
    catalog: None,
    outsider: User,
    sort: str,
    order: str,
    expected: list[str],
) -> None:
    sign_in(outsider)

    assert list_keys(client, {"sort": sort, "order": order}) == expected


def test_recently_updated_tickets_come_first(
    client: TestClient, sign_in: SignIn, catalog: None, reporter: User
) -> None:
    sign_in(reporter)
    response = client.patch(
        "/api/tickets/AVR-1", json={"title": "Checkout crash on Safari", "version": 1}
    )
    assert response.status_code == 200

    assert list_keys(client)[0] == "AVR-1"


def test_paginates(client: TestClient, sign_in: SignIn, catalog: None, outsider: User) -> None:
    sign_in(outsider)

    body = client.get("/api/tickets", params={"page": 2, "page_size": 2}).json()

    assert [item["key"] for item in body["items"]] == ["AVR-3", "AVR-2"]
    assert (body["total"], body["page"], body["page_size"]) == (5, 2, 2)


@pytest.mark.parametrize(
    "params",
    [
        {"sort": "title"},
        {"order": "up"},
        {"status": "done"},
        {"type": "epic"},
        {"priority": "critical"},
        {"page": 0},
        {"page_size": MAX_PAGE_SIZE + 1},
        {"q": "x" * 101},
    ],
)
def test_rejects_invalid_parameters(
    client: TestClient, sign_in: SignIn, outsider: User, params: dict[str, Any]
) -> None:
    sign_in(outsider)

    response = client.get("/api/tickets", params=params)

    assert response.status_code == 422
    assert response.json()["error"] == "validation_error"


def test_archived_project_tickets_stay_listed_and_searchable(
    client: TestClient, db_session: Session, sign_in: SignIn, avora_lead: User, outsider: User
) -> None:
    circle = create_project(db_session, lead=avora_lead, key="CIR", name="Circle", archived=True)
    create_ticket(db_session, project=circle, title="Legacy importer fails")
    sign_in(outsider)

    assert list_keys(client) == ["CIR-1"]
    assert list_keys(client, {"q": "importer"}) == ["CIR-1"]
    assert list_keys(client, {"q": "cir-1"}) == ["CIR-1"]
