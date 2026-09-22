"""Attachments API (Attachments M4 contract) with in-memory storage."""

from datetime import datetime
from typing import Any, BinaryIO
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.constants import MAX_ATTACHMENT_BYTES, MAX_FILES_PER_UPLOAD
from app.integrations.storage.constants import IN_MEMORY_STORAGE_BASE_URL
from app.integrations.storage.errors import StorageUnavailableError
from app.integrations.storage.memory import InMemoryFileStorage
from app.models import Project, TicketAttachment, User
from tests.api.tickets.conftest import USER_SUMMARY_FIELDS, CreateTicket, SignIn
from tests.support.factories import create_project, create_ticket, create_user

KEY = "AVR-1"
ATTACHMENT_FIELDS = {
    "id",
    "file_name",
    "content_type",
    "size_bytes",
    "uploader",
    "comment_id",
    "created_at",
    "opens_inline",
    "permissions",
}
PNG_BYTES = b"\x89PNG\r\n\x1a\n fake image"
TEXT_BYTES = b"GET /checkout 500\n"
UploadPart = tuple[str, bytes, str]
PNG: UploadPart = ("screenshot.png", PNG_BYTES, "image/png")
LOG: UploadPart = ("server.log", TEXT_BYTES, "text/plain")


class FlakyFileStorage(InMemoryFileStorage):
    """Accepts `successful_puts` uploads, then fails; deletes fail only if `failing_deletes`."""

    def __init__(self, *, successful_puts: int, failing_deletes: bool = False) -> None:
        super().__init__()
        self._remaining_puts = successful_puts
        self._failing_deletes = failing_deletes

    def put(self, key: str, data: BinaryIO, *, content_type: str, size_bytes: int) -> None:
        if self._remaining_puts == 0:
            raise StorageUnavailableError()
        self._remaining_puts -= 1
        super().put(key, data, content_type=content_type, size_bytes=size_bytes)

    def delete(self, key: str) -> None:
        if self._failing_deletes:
            raise StorageUnavailableError()
        super().delete(key)


@pytest.fixture
def ticket(create_ticket_as: CreateTicket, avora: Project, reporter: User) -> dict[str, Any]:
    """AVR-1, reported by `reporter` and assigned to `avora_lead`; `reporter` is signed in."""
    return create_ticket_as(reporter)


def upload(
    client: TestClient,
    *parts: UploadPart,
    key: str = KEY,
    comment_id: object | None = None,
) -> Any:
    data = {} if comment_id is None else {"comment_id": str(comment_id)}
    return client.post(
        f"/api/tickets/{key}/attachments",
        files=[("files", part) for part in parts],
        data=data,
    )


def uploaded(client: TestClient, *parts: UploadPart, key: str = KEY) -> list[dict[str, Any]]:
    response = upload(client, *parts, key=key)
    assert response.status_code == 201, response.json()
    return response.json()["items"]


def listed(client: TestClient, key: str = KEY) -> list[dict[str, Any]]:
    response = client.get(f"/api/tickets/{key}/attachments")
    assert response.status_code == 200, response.json()
    return response.json()["items"]


def detail(client: TestClient, key: str = KEY) -> dict[str, Any]:
    return client.get(f"/api/tickets/{key}").json()


def history(client: TestClient, key: str = KEY) -> list[dict[str, Any]]:
    return client.get(f"/api/tickets/{key}/history", params={"page_size": 100}).json()["items"]


def download(client: TestClient, attachment_id: object) -> Any:
    return client.get(f"/api/attachments/{attachment_id}/download", follow_redirects=False)


def field_errors(response: Any) -> list[str]:
    return [item["field"] for item in response.json()["fields"]]


def stored_attachment(session: Session, *, ticket_id: UUID, uploader: User) -> TicketAttachment:
    attachment_id = uuid4()
    attachment = TicketAttachment(
        id=attachment_id,
        ticket_id=ticket_id,
        uploader_id=uploader.id,
        file_name="old.pdf",
        content_type="application/pdf",
        size_bytes=10,
        storage_key=f"tickets/{ticket_id}/{attachment_id}/old.pdf",
    )
    session.add(attachment)
    session.commit()
    return attachment


# Upload


def test_uploads_files_and_stores_them_privately(
    client: TestClient,
    ticket: dict[str, Any],
    reporter: User,
    file_storage: InMemoryFileStorage,
) -> None:
    response = upload(client, PNG, LOG)

    body = response.json()
    assert response.status_code == 201
    assert body["errors"] == []
    png, log = body["items"]
    assert set(png) == ATTACHMENT_FIELDS
    assert set(png["uploader"]) == USER_SUMMARY_FIELDS
    assert (png["file_name"], png["content_type"], png["size_bytes"]) == (
        "screenshot.png",
        "image/png",
        len(PNG_BYTES),
    )
    assert (log["file_name"], log["content_type"], log["opens_inline"]) == (
        "server.log",
        "text/plain",
        False,
    )
    assert png["opens_inline"] is True
    assert png["uploader"]["id"] == str(reporter.id)
    assert png["comment_id"] is None
    assert png["created_at"].endswith("Z")
    assert png["permissions"] == {"can_delete": True}
    png_key = f"tickets/{ticket['id']}/{png['id']}/screenshot.png"
    stored = file_storage.get(png_key)
    assert stored is not None
    assert (stored.data, stored.content_type) == (PNG_BYTES, "image/png")
    assert len(file_storage.keys) == 2


def test_lists_attachments_oldest_first_for_any_staff_member(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], outsider: User
) -> None:
    first = uploaded(client, PNG)
    second = uploaded(client, LOG, PNG)
    sign_in(outsider)

    response = client.get("/api/tickets/avr-1/attachments")

    assert response.status_code == 200
    assert set(response.json()) == {"items"}
    items = response.json()["items"]
    assert [item["id"] for item in items] == [item["id"] for item in first + second]
    assert all(item["permissions"] == {"can_delete": False} for item in items)


@pytest.mark.parametrize(
    ("viewer", "can_delete"),
    [
        ("reporter", True),
        ("avora_lead", True),
        ("tech_lead", True),
        ("developer", False),
        ("tensor_lead", False),
        ("outsider", False),
    ],
)
def test_listed_delete_permission_depends_on_the_viewer(
    request: pytest.FixtureRequest,
    client: TestClient,
    sign_in: SignIn,
    ticket: dict[str, Any],
    tensor: Project,
    tech_lead: User,
    viewer: str,
    can_delete: bool,
) -> None:
    uploaded(client, PNG)
    sign_in(request.getfixturevalue(viewer))

    assert [item["permissions"] for item in listed(client)] == [{"can_delete": can_delete}]


def test_rejected_files_are_reported_next_to_accepted_ones(
    client: TestClient, ticket: dict[str, Any], file_storage: InMemoryFileStorage
) -> None:
    response = upload(
        client,
        ("huge.mp4", b"0" * (MAX_ATTACHMENT_BYTES + 1), "video/mp4"),
        PNG,
        ("page.html", b"<script>alert(1)</script>", "text/html"),
        ("empty.txt", b"", "text/plain"),
        ("drawing.svg", b"<svg/>", "image/svg+xml"),
        ("disguised.png", b"<html>", "text/html"),
        ("C:\\Users\\me\\notes<1>.txt", TEXT_BYTES, "text/plain"),
    )

    body = response.json()
    assert response.status_code == 201
    assert [item["file_name"] for item in body["items"]] == ["screenshot.png", "notes_1.txt"]
    assert body["errors"] == [
        {
            "file_name": "huge.mp4",
            "error": "attachment_too_large",
            "detail": "Files can be at most 25 MB.",
        },
        {
            "file_name": "page.html",
            "error": "attachment_type_not_allowed",
            "detail": "This file type is not allowed.",
        },
        {"file_name": "empty.txt", "error": "attachment_empty", "detail": "This file is empty."},
        {
            "file_name": "drawing.svg",
            "error": "attachment_type_not_allowed",
            "detail": "This file type is not allowed.",
        },
        {
            "file_name": "disguised.png",
            "error": "attachment_type_not_allowed",
            "detail": "This file type is not allowed.",
        },
    ]
    assert len(file_storage.keys) == 2


def test_a_file_at_the_size_limit_is_accepted(client: TestClient, ticket: dict[str, Any]) -> None:
    items = uploaded(client, ("recording.mp4", b"0" * MAX_ATTACHMENT_BYTES, "video/mp4"))

    assert items[0]["size_bytes"] == MAX_ATTACHMENT_BYTES


def test_all_files_rejected_still_returns_created_and_changes_nothing(
    client: TestClient, ticket: dict[str, Any], file_storage: InMemoryFileStorage
) -> None:
    before = detail(client)
    history_before = history(client)

    response = upload(client, ("empty.png", b"", "image/png"), ("run.exe", b"MZ", "text/plain"))

    assert response.status_code == 201
    assert response.json()["items"] == []
    assert [error["error"] for error in response.json()["errors"]] == [
        "attachment_empty",
        "attachment_type_not_allowed",
    ]
    assert file_storage.keys == frozenset()
    assert detail(client)["updated_at"] == before["updated_at"]
    assert history(client) == history_before


def test_uploads_write_history_and_touch_the_ticket_without_a_new_version(
    client: TestClient, ticket: dict[str, Any], reporter: User
) -> None:
    before = detail(client)

    uploaded(client, PNG, LOG)

    after = detail(client)
    added = [entry for entry in history(client) if entry["field"] == "attachment_added"]
    assert [(entry["old_value"], entry["new_value"]) for entry in added] == [
        (None, "screenshot.png"),
        (None, "server.log"),
    ]
    assert all(entry["actor"]["id"] == str(reporter.id) for entry in added)
    assert after["version"] == before["version"]
    assert datetime.fromisoformat(after["updated_at"]) > datetime.fromisoformat(
        before["updated_at"]
    )


def test_ticket_detail_counts_attachments_and_offers_attaching(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], outsider: User
) -> None:
    assert detail(client)["attachment_count"] == 0
    uploaded(client, PNG, LOG)
    sign_in(outsider)

    body = detail(client)

    assert body["attachment_count"] == 2
    assert body["permissions"]["can_attach"] is True


@pytest.mark.parametrize("count", [0, MAX_FILES_PER_UPLOAD + 1])
def test_upload_needs_one_to_ten_files(
    client: TestClient, ticket: dict[str, Any], file_storage: InMemoryFileStorage, count: int
) -> None:
    response = upload(client, *[PNG] * count)

    assert response.status_code == 422
    assert response.json()["error"] == "validation_error"
    assert field_errors(response) == ["files"]
    assert file_storage.keys == frozenset()


def test_upload_accepts_the_maximum_number_of_files(
    client: TestClient, ticket: dict[str, Any]
) -> None:
    assert len(uploaded(client, *[PNG] * MAX_FILES_PER_UPLOAD)) == MAX_FILES_PER_UPLOAD


def test_files_can_be_attached_to_the_uploaders_comment(
    client: TestClient, ticket: dict[str, Any]
) -> None:
    comment = client.post(f"/api/tickets/{KEY}/comments", json={"body": "See screenshot"}).json()

    response = upload(client, PNG, comment_id=comment["id"])

    assert response.status_code == 201
    assert response.json()["items"][0]["comment_id"] == comment["id"]


def test_attachments_stay_on_the_ticket_when_their_comment_is_deleted(
    client: TestClient, ticket: dict[str, Any]
) -> None:
    comment = client.post(f"/api/tickets/{KEY}/comments", json={"body": "See screenshot"}).json()
    upload(client, PNG, comment_id=comment["id"])

    assert client.delete(f"/api/comments/{comment['id']}").status_code == 204

    assert [item["file_name"] for item in listed(client)] == ["screenshot.png"]
    assert detail(client)["attachment_count"] == 1


@pytest.mark.parametrize(
    "case", ["unknown", "other_ticket", "deleted", "other_author", "malformed"]
)
def test_comment_id_must_be_the_uploaders_live_comment_on_this_ticket(
    client: TestClient,
    sign_in: SignIn,
    ticket: dict[str, Any],
    reporter: User,
    outsider: User,
    file_storage: InMemoryFileStorage,
    case: str,
) -> None:
    sign_in(reporter)
    other = client.post(
        "/api/tickets", json={"project_key": "AVR", "title": "Other", "type": "bug"}
    )
    assert other.status_code == 201
    own = client.post(f"/api/tickets/{KEY}/comments", json={"body": "Mine"}).json()
    comment_ids = {
        "unknown": str(uuid4()),
        "other_ticket": client.post("/api/tickets/AVR-2/comments", json={"body": "x"}).json()["id"],
        "deleted": own["id"],
        "other_author": own["id"],
        "malformed": "not-a-uuid",
    }
    if case == "deleted":
        assert client.delete(f"/api/comments/{own['id']}").status_code == 204
    if case == "other_author":
        sign_in(outsider)

    response = upload(client, PNG, comment_id=comment_ids[case])

    assert response.status_code == 422
    assert field_errors(response) == ["comment_id"]
    assert file_storage.keys == frozenset()


def test_archived_projects_reject_uploads_but_still_list(
    client: TestClient, db_session: Session, sign_in: SignIn, outsider: User
) -> None:
    lead = create_user(db_session, display_name="Circle Lead")
    circle = create_project(db_session, lead=lead, key="CIR", name="Circle", archived=True)
    archived_ticket = create_ticket(db_session, project=circle)
    stored_attachment(db_session, ticket_id=archived_ticket.id, uploader=lead)
    sign_in(outsider)

    response = upload(client, PNG, key="CIR-1")

    assert response.status_code == 409
    assert response.json()["error"] == "project_archived"
    assert len(listed(client, "CIR-1")) == 1
    assert detail(client, "CIR-1")["permissions"]["can_attach"] is False


def test_unknown_and_deleted_tickets_are_not_found(
    client: TestClient, db_session: Session, sign_in: SignIn, avora: Project, outsider: User
) -> None:
    deleted = create_ticket(db_session, project=avora, deleted=True)
    sign_in(outsider)

    for key in (deleted.key, "AVR-99", "nonsense"):
        assert upload(client, PNG, key=key).status_code == 404
        assert client.get(f"/api/tickets/{key}/attachments").status_code == 404


def test_attachment_endpoints_require_a_session(client: TestClient, ticket: dict[str, Any]) -> None:
    attachment = uploaded(client, PNG)[0]
    client.cookies.clear()

    assert upload(client, PNG).status_code == 401
    assert client.get(f"/api/tickets/{KEY}/attachments").status_code == 401
    assert download(client, attachment["id"]).status_code == 401
    assert client.delete(f"/api/attachments/{attachment['id']}").status_code == 401


# Storage failures


def test_without_storage_writes_and_downloads_fail_but_listing_works(
    client: TestClient, ticket: dict[str, Any]
) -> None:
    attachment = uploaded(client, PNG)[0]
    client.app.state.file_storage = None

    for response in (
        upload(client, PNG),
        download(client, attachment["id"]),
        client.delete(f"/api/attachments/{attachment['id']}"),
    ):
        assert response.status_code == 502
        assert response.json()["error"] == "storage_error"
    assert [item["id"] for item in listed(client)] == [attachment["id"]]


def test_a_storage_failure_keeps_nothing_from_the_request(
    client: TestClient, ticket: dict[str, Any]
) -> None:
    storage = FlakyFileStorage(successful_puts=2)
    client.app.state.file_storage = storage
    before = detail(client)
    history_before = history(client)

    response = upload(client, PNG, ("empty.txt", b"", "text/plain"), LOG, PNG)

    assert response.status_code == 502
    assert response.json()["error"] == "storage_error"
    assert storage.keys == frozenset()
    assert len(storage.deleted_keys) == 2
    assert listed(client) == []
    assert history(client) == history_before
    after = detail(client)
    assert (after["attachment_count"], after["updated_at"]) == (0, before["updated_at"])


def test_a_failed_cleanup_does_not_hide_the_storage_error(
    client: TestClient, ticket: dict[str, Any]
) -> None:
    client.app.state.file_storage = FlakyFileStorage(successful_puts=1, failing_deletes=True)

    response = upload(client, PNG, LOG)

    assert response.status_code == 502
    assert response.json()["error"] == "storage_error"
    assert listed(client) == []


# Download


@pytest.mark.parametrize(
    ("part", "disposition"),
    [
        (PNG, "inline"),
        (("invoice.pdf", b"%PDF-1.7", "application/pdf"), "inline"),
        (LOG, "attachment"),
    ],
)
def test_download_redirects_to_a_short_lived_link(
    client: TestClient,
    sign_in: SignIn,
    ticket: dict[str, Any],
    outsider: User,
    part: UploadPart,
    disposition: str,
) -> None:
    attachment = uploaded(client, part)[0]
    sign_in(outsider)

    response = download(client, attachment["id"])

    assert response.status_code == 302
    assert response.headers["cache-control"] == "no-store"
    location = urlsplit(response.headers["location"])
    query = parse_qs(location.query)
    assert f"{location.scheme}://{location.netloc}" == IN_MEMORY_STORAGE_BASE_URL
    assert location.path.endswith(f"/{attachment['id']}/{part[0]}")
    assert query["response-content-disposition"][0].startswith(f"{disposition};")
    assert query["response-content-type"] == [attachment["content_type"]]
    assert query["expires-in"] == ["300"]


def test_archived_project_attachments_can_still_be_downloaded(
    client: TestClient, db_session: Session, sign_in: SignIn, outsider: User
) -> None:
    lead = create_user(db_session, display_name="Circle Lead")
    circle = create_project(db_session, lead=lead, key="CIR", name="Circle", archived=True)
    archived_ticket = create_ticket(db_session, project=circle)
    attachment = stored_attachment(db_session, ticket_id=archived_ticket.id, uploader=lead)
    sign_in(outsider)

    assert download(client, attachment.id).status_code == 302


def test_unknown_deleted_or_hidden_attachments_are_not_found(
    client: TestClient, sign_in: SignIn, ticket: dict[str, Any], tech_lead: User
) -> None:
    removed, on_deleted_ticket = uploaded(client, PNG, LOG)
    assert client.delete(f"/api/attachments/{removed['id']}").status_code == 204
    sign_in(tech_lead)
    assert client.delete(f"/api/tickets/{KEY}").status_code == 204

    for attachment_id in (uuid4(), removed["id"], on_deleted_ticket["id"]):
        response = download(client, attachment_id)
        assert response.status_code == 404
        assert response.json() == {"error": "not_found", "detail": "Attachment not found."}
        assert client.delete(f"/api/attachments/{attachment_id}").status_code == 404


# Delete


@pytest.mark.parametrize("deleter", ["reporter", "avora_lead", "tech_lead"])
def test_uploader_and_leads_delete_and_the_object_is_removed_afterwards(
    request: pytest.FixtureRequest,
    client: TestClient,
    sign_in: SignIn,
    ticket: dict[str, Any],
    tech_lead: User,
    file_storage: InMemoryFileStorage,
    deleter: str,
) -> None:
    kept, removed = uploaded(client, LOG, PNG)
    removed_key = f"tickets/{ticket['id']}/{removed['id']}/screenshot.png"
    user = request.getfixturevalue(deleter)
    sign_in(user)
    before = detail(client)

    response = client.delete(f"/api/attachments/{removed['id']}")

    assert response.status_code == 204
    assert response.content == b""
    assert file_storage.deleted_keys == [removed_key]
    assert removed_key not in file_storage.keys
    assert [item["id"] for item in listed(client)] == [kept["id"]]
    after = detail(client)
    assert after["attachment_count"] == 1
    assert after["version"] == before["version"]
    assert datetime.fromisoformat(after["updated_at"]) > datetime.fromisoformat(
        before["updated_at"]
    )
    last = history(client)[-1]
    assert (last["field"], last["old_value"], last["new_value"]) == (
        "attachment_removed",
        "screenshot.png",
        None,
    )
    assert last["actor"]["id"] == str(user.id)


@pytest.mark.parametrize("deleter", ["developer", "tensor_lead", "outsider"])
def test_other_users_may_not_delete(
    request: pytest.FixtureRequest,
    client: TestClient,
    sign_in: SignIn,
    ticket: dict[str, Any],
    tensor: Project,
    file_storage: InMemoryFileStorage,
    deleter: str,
) -> None:
    attachment = uploaded(client, PNG)[0]
    sign_in(request.getfixturevalue(deleter))

    response = client.delete(f"/api/attachments/{attachment['id']}")

    assert response.status_code == 403
    assert response.json() == {
        "error": "forbidden",
        "detail": (
            "Only the uploader, the project lead, or the tech lead can delete this attachment."
        ),
    }
    assert file_storage.deleted_keys == []
    assert len(listed(client)) == 1


def test_archived_projects_reject_deletes(
    client: TestClient, db_session: Session, sign_in: SignIn, tech_lead: User, outsider: User
) -> None:
    lead = create_user(db_session, display_name="Circle Lead")
    circle = create_project(db_session, lead=lead, key="CIR", name="Circle", archived=True)
    archived_ticket = create_ticket(db_session, project=circle)
    attachment = stored_attachment(db_session, ticket_id=archived_ticket.id, uploader=lead)

    sign_in(tech_lead)
    archived = client.delete(f"/api/attachments/{attachment.id}")
    sign_in(outsider)
    forbidden = client.delete(f"/api/attachments/{attachment.id}")

    assert (archived.status_code, archived.json()["error"]) == (409, "project_archived")
    assert (forbidden.status_code, forbidden.json()["error"]) == (403, "forbidden")
    assert len(listed(client, "CIR-1")) == 1


def test_a_failed_background_removal_does_not_fail_the_delete(
    client: TestClient, ticket: dict[str, Any], file_storage: InMemoryFileStorage
) -> None:
    attachment = uploaded(client, PNG)[0]
    file_storage.unavailable = True

    response = client.delete(f"/api/attachments/{attachment['id']}")

    assert response.status_code == 204
    assert listed(client) == []
