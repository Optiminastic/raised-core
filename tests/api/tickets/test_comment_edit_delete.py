"""Comment permissions in responses, editing, and deleting (Comments M4 contract)."""

from datetime import datetime
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.constants import COMMENT_BODY_MAX_LENGTH
from app.domain.enums import UserStatus
from app.models import Project, TicketComment, User
from tests.api.tickets.conftest import CreateTicket, SignIn
from tests.support.factories import create_project, create_ticket, create_user

KEY = "AVR-1"
BOTH_ALLOWED = {"can_edit": True, "can_delete": True}
DELETE_ONLY = {"can_edit": False, "can_delete": True}
NEITHER = {"can_edit": False, "can_delete": False}


@pytest.fixture
def ticket(create_ticket_as: CreateTicket, avora: Project, reporter: User) -> dict[str, Any]:
    """AVR-1, reported by `reporter` and assigned to `avora_lead`."""
    return create_ticket_as(reporter)


@pytest.fixture
def comment(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], developer: User
) -> dict[str, Any]:
    """A comment by `developer` on AVR-1."""
    sign_in(developer)
    response = client.post(f"/api/tickets/{KEY}/comments", json={"body": "Looking into it."})
    assert response.status_code == 201, response.json()
    return response.json()


def edit(client: TestClient, comment_id: object, body: object) -> Any:
    return client.patch(f"/api/comments/{comment_id}", json={"body": body})


def listed_comments(client: TestClient, key: str = KEY) -> list[dict[str, Any]]:
    return client.get(f"/api/tickets/{key}/comments").json()["items"]


def ticket_detail(client: TestClient, key: str = KEY) -> dict[str, Any]:
    return client.get(f"/api/tickets/{key}").json()


def history_total(client: TestClient, key: str = KEY) -> int:
    return client.get(f"/api/tickets/{key}/history").json()["total"]


def archived_comment(session: Session, author: User) -> TicketComment:
    lead = create_user(session, display_name="Circle Lead")
    circle = create_project(session, lead=lead, key="CIR", name="Circle", archived=True)
    archived_ticket = create_ticket(session, project=circle)
    written = TicketComment(ticket_id=archived_ticket.id, author_id=author.id, body="Old note")
    session.add(written)
    session.commit()
    return written


def test_the_author_sees_both_permissions_on_create(comment: dict[str, Any]) -> None:
    assert comment["permissions"] == BOTH_ALLOWED


@pytest.mark.parametrize(
    ("viewer", "expected"),
    [
        ("developer", BOTH_ALLOWED),
        ("tech_lead", DELETE_ONLY),
        ("avora_lead", NEITHER),
        ("reporter", NEITHER),
        ("outsider", NEITHER),
    ],
)
def test_listed_permissions_depend_on_the_viewer(
    request: pytest.FixtureRequest,
    client: TestClient,
    sign_in: SignIn,
    comment: dict[str, Any],
    tech_lead: User,
    viewer: str,
    expected: dict[str, bool],
) -> None:
    sign_in(request.getfixturevalue(viewer))

    items = listed_comments(client)

    assert [item["permissions"] for item in items] == [expected]


def test_archived_projects_list_comments_without_permissions(
    client: TestClient, db_session: Session, sign_in: SignIn, tech_lead: User
) -> None:
    archived_comment(db_session, author=tech_lead)
    sign_in(tech_lead)

    assert [item["permissions"] for item in listed_comments(client, "CIR-1")] == [NEITHER]


def test_the_author_edits_a_comment(
    client: TestClient, comment: dict[str, Any], ticket: dict[str, Any]
) -> None:
    before = ticket_detail(client)
    history_before = history_total(client)

    response = edit(client, comment["id"], "  Fixed in the next release.\n")

    body = response.json()
    assert response.status_code == 200
    assert body["id"] == comment["id"]
    assert body["body"] == "Fixed in the next release."
    assert body["edited_at"].endswith("Z")
    assert body["created_at"] == comment["created_at"]
    assert body["permissions"] == BOTH_ALLOWED
    assert [item["body"] for item in listed_comments(client)] == ["Fixed in the next release."]
    after = ticket_detail(client)
    assert after["version"] == before["version"]
    assert datetime.fromisoformat(after["updated_at"]) > datetime.fromisoformat(
        before["updated_at"]
    )
    assert history_total(client) == history_before


def test_an_unchanged_body_touches_nothing(client: TestClient, comment: dict[str, Any]) -> None:
    before = ticket_detail(client)

    response = edit(client, comment["id"], "Looking into it.  ")

    assert response.status_code == 200
    assert response.json()["edited_at"] is None
    assert ticket_detail(client)["updated_at"] == before["updated_at"]


@pytest.mark.parametrize("editor", ["tech_lead", "avora_lead", "reporter", "outsider"])
def test_only_the_author_may_edit(
    request: pytest.FixtureRequest,
    client: TestClient,
    sign_in: SignIn,
    comment: dict[str, Any],
    tech_lead: User,
    editor: str,
) -> None:
    sign_in(request.getfixturevalue(editor))

    response = edit(client, comment["id"], "Hijacked")

    assert response.status_code == 403
    assert response.json() == {
        "error": "forbidden",
        "detail": "Only the author can edit this comment.",
    }
    assert [item["body"] for item in listed_comments(client)] == ["Looking into it."]


@pytest.mark.parametrize(
    "payload",
    [
        {"body": ""},
        {"body": "  \n"},
        {"body": "B" * (COMMENT_BODY_MAX_LENGTH + 1)},
        {},
        {"body": "Hi", "edited_at": None},
    ],
)
def test_edit_rejects_invalid_payloads(
    client: TestClient, comment: dict[str, Any], payload: dict[str, Any]
) -> None:
    response = client.patch(f"/api/comments/{comment['id']}", json=payload)

    assert response.status_code == 422
    assert response.json()["error"] == "validation_error"


def test_edit_accepts_a_body_at_the_length_limit(
    client: TestClient, comment: dict[str, Any]
) -> None:
    assert edit(client, comment["id"], "B" * COMMENT_BODY_MAX_LENGTH).status_code == 200


def test_unknown_comments_are_not_found(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], developer: User
) -> None:
    sign_in(developer)
    unknown = uuid4()

    for response in (edit(client, unknown, "Hello"), client.delete(f"/api/comments/{unknown}")):
        assert response.status_code == 404
        assert response.json() == {"error": "not_found", "detail": "Comment not found."}


def test_comments_on_deleted_tickets_are_not_found(
    client: TestClient,
    db_session: Session,
    sign_in: SignIn,
    comment: dict[str, Any],
    tech_lead: User,
    developer: User,
) -> None:
    sign_in(tech_lead)
    assert client.delete(f"/api/tickets/{KEY}").status_code == 204
    sign_in(developer)

    assert edit(client, comment["id"], "Hello").status_code == 404
    assert client.delete(f"/api/comments/{comment['id']}").status_code == 404


def test_archived_projects_reject_the_author_with_conflict(
    client: TestClient, db_session: Session, sign_in: SignIn, developer: User
) -> None:
    written = archived_comment(db_session, author=developer)
    sign_in(developer)

    for response in (
        edit(client, written.id, "Update"),
        client.delete(f"/api/comments/{written.id}"),
    ):
        assert response.status_code == 409
        assert response.json()["error"] == "project_archived"


def test_archived_projects_reject_the_tech_lead_delete_with_conflict(
    client: TestClient, db_session: Session, sign_in: SignIn, developer: User, tech_lead: User
) -> None:
    written = archived_comment(db_session, author=developer)
    sign_in(tech_lead)

    response = client.delete(f"/api/comments/{written.id}")

    assert response.status_code == 409
    assert response.json()["error"] == "project_archived"


def test_archived_projects_reject_other_users_as_forbidden(
    client: TestClient, db_session: Session, sign_in: SignIn, developer: User, outsider: User
) -> None:
    written = archived_comment(db_session, author=developer)
    sign_in(outsider)

    assert edit(client, written.id, "Update").status_code == 403
    assert client.delete(f"/api/comments/{written.id}").status_code == 403


@pytest.mark.parametrize("deleter", ["developer", "tech_lead"])
def test_the_author_or_tech_lead_deletes_a_comment(
    request: pytest.FixtureRequest,
    client: TestClient,
    sign_in: SignIn,
    comment: dict[str, Any],
    tech_lead: User,
    deleter: str,
) -> None:
    sign_in(request.getfixturevalue(deleter))
    before = ticket_detail(client)
    history_before = history_total(client)
    assert before["comment_count"] == 1

    response = client.delete(f"/api/comments/{comment['id']}")

    assert response.status_code == 204
    assert response.content == b""
    after = ticket_detail(client)
    assert listed_comments(client) == []
    assert client.get(f"/api/tickets/{KEY}/comments").json()["total"] == 0
    assert after["comment_count"] == 0
    assert after["version"] == before["version"]
    assert datetime.fromisoformat(after["updated_at"]) > datetime.fromisoformat(
        before["updated_at"]
    )
    assert history_total(client) == history_before


@pytest.mark.parametrize("deleter", ["avora_lead", "reporter", "outsider"])
def test_other_users_may_not_delete(
    request: pytest.FixtureRequest,
    client: TestClient,
    sign_in: SignIn,
    comment: dict[str, Any],
    deleter: str,
) -> None:
    sign_in(request.getfixturevalue(deleter))

    response = client.delete(f"/api/comments/{comment['id']}")

    assert response.status_code == 403
    assert response.json() == {
        "error": "forbidden",
        "detail": "Only the author or the tech lead can delete this comment.",
    }
    assert len(listed_comments(client)) == 1


def test_a_deleted_comment_cannot_be_edited_or_deleted_again(
    client: TestClient, comment: dict[str, Any]
) -> None:
    assert client.delete(f"/api/comments/{comment['id']}").status_code == 204

    assert edit(client, comment["id"], "Back again").status_code == 404
    assert client.delete(f"/api/comments/{comment['id']}").status_code == 404


def test_edit_and_delete_require_a_session(client: TestClient, comment: dict[str, Any]) -> None:
    client.cookies.clear()

    assert edit(client, comment["id"], "Anonymous").status_code == 401
    assert client.delete(f"/api/comments/{comment['id']}").status_code == 401


def test_a_deactivated_author_is_signed_out(
    client: TestClient, db_session: Session, comment: dict[str, Any], developer: User
) -> None:
    developer.status = UserStatus.DEACTIVATED
    db_session.commit()

    assert edit(client, comment["id"], "Still me").status_code == 401
    assert client.delete(f"/api/comments/{comment['id']}").status_code == 401


def test_malformed_comment_ids_are_rejected(client: TestClient, comment: dict[str, Any]) -> None:
    assert edit(client, "not-a-uuid", "Hello").status_code == 422
