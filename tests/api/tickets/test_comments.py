from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.constants import COMMENT_BODY_MAX_LENGTH
from app.models import Project, User
from tests.api.tickets.conftest import USER_SUMMARY_FIELDS, CreateTicket, SignIn
from tests.support.factories import create_project, create_ticket

COMMENT_FIELDS = {"id", "author", "body", "created_at", "edited_at", "permissions"}


@pytest.fixture
def ticket(create_ticket_as: CreateTicket, avora: Project, reporter: User) -> dict[str, Any]:
    return create_ticket_as(reporter)


def post_comment(client: TestClient, body: Any, key: str = "AVR-1") -> Any:
    return client.post(f"/api/tickets/{key}/comments", json={"body": body})


def test_any_staff_member_comments_and_becomes_a_watcher(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], outsider: User
) -> None:
    sign_in(outsider)

    response = post_comment(client, "  Same here on Firefox.\n")

    body = response.json()
    assert response.status_code == 201
    assert set(body) == COMMENT_FIELDS
    assert set(body["author"]) == USER_SUMMARY_FIELDS
    assert body["author"]["id"] == str(outsider.id)
    assert body["body"] == "Same here on Firefox."
    assert body["created_at"].endswith("Z")
    assert body["edited_at"] is None
    detail = client.get("/api/tickets/AVR-1").json()
    assert (detail["is_watching"], detail["watcher_count"], detail["comment_count"]) == (
        True,
        3,
        1,
    )


def test_commenting_updates_the_ticket_without_changing_its_version(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], outsider: User
) -> None:
    sign_in(outsider)

    post_comment(client, "Bump")

    detail = client.get("/api/tickets/AVR-1").json()
    assert detail["version"] == 1
    assert datetime.fromisoformat(detail["updated_at"]) > datetime.fromisoformat(
        ticket["updated_at"]
    )


def test_lists_comments_oldest_first_with_pagination(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], outsider: User, reporter: User
) -> None:
    sign_in(outsider)
    post_comment(client, "First")
    sign_in(reporter)
    post_comment(client, "Second")
    post_comment(client, "Third")

    everything = client.get("/api/tickets/avr-1/comments").json()
    second_page = client.get(
        "/api/tickets/AVR-1/comments", params={"page": 2, "page_size": 2}
    ).json()

    assert [item["body"] for item in everything["items"]] == ["First", "Second", "Third"]
    assert everything["total"] == 3
    assert [item["body"] for item in second_page["items"]] == ["Third"]
    assert (second_page["page"], second_page["page_size"]) == (2, 2)


@pytest.mark.parametrize(
    "payload",
    [
        {"body": ""},
        {"body": "   \n"},
        {"body": "B" * (COMMENT_BODY_MAX_LENGTH + 1)},
        {},
        {"body": "Hi", "mentions": []},
    ],
)
def test_rejects_invalid_payloads(
    client: TestClient,
    sign_in: SignIn,
    ticket: dict[str, Any],
    outsider: User,
    payload: dict[str, Any],
) -> None:
    sign_in(outsider)

    response = client.post("/api/tickets/AVR-1/comments", json=payload)

    assert response.status_code == 422
    assert response.json()["error"] == "validation_error"


def test_body_at_the_length_limit_is_accepted(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], outsider: User
) -> None:
    sign_in(outsider)

    response = post_comment(client, "B" * COMMENT_BODY_MAX_LENGTH)

    assert response.status_code == 201


def test_archived_project_tickets_cannot_be_commented(
    client: TestClient, db_session: Session, sign_in: SignIn, avora_lead: User, outsider: User
) -> None:
    circle = create_project(db_session, lead=avora_lead, key="CIR", name="Circle", archived=True)
    create_ticket(db_session, project=circle)
    sign_in(outsider)

    response = post_comment(client, "Hello?", key="CIR-1")

    assert response.status_code == 409
    assert response.json()["error"] == "project_archived"
    assert client.get("/api/tickets/CIR-1/comments").json()["total"] == 0


def test_deleted_ticket_comments_are_not_found(
    client: TestClient, db_session: Session, sign_in: SignIn, avora: Project, outsider: User
) -> None:
    deleted = create_ticket(db_session, project=avora, deleted=True)
    sign_in(outsider)

    assert post_comment(client, "Hello?", key=deleted.key).status_code == 404
    assert client.get(f"/api/tickets/{deleted.key}/comments").status_code == 404
