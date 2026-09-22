"""Attachment service behavior that the API cannot trigger on demand."""

import io

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.integrations.storage.memory import InMemoryFileStorage
from app.models import Ticket, TicketAttachment, TicketHistory
from app.repositories.attachment_repository import AttachmentRepository
from app.services.attachment_service import AttachmentService, IncomingFile
from tests.support.factories import create_ticket, create_user
from tests.support.queries import recorded_selects

CONTENT = b"first line\n"


class DatabaseDown(Exception):
    pass


def text_file(name: str = "notes.txt") -> IncomingFile:
    return IncomingFile(
        file_name=name, content_type="text/plain", data=io.BytesIO(CONTENT), size_bytes=len(CONTENT)
    )


def count(session: Session, model: type[TicketAttachment] | type[TicketHistory]) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


def test_a_database_failure_removes_the_objects_already_stored(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    ticket = create_ticket(db_session)
    uploader = create_user(db_session)
    storage = InMemoryFileStorage()
    attachments_before = count(db_session, TicketAttachment)

    def fail(*_: object) -> None:
        raise DatabaseDown()

    monkeypatch.setattr(AttachmentRepository, "add_all", fail)

    with pytest.raises(DatabaseDown):
        AttachmentService(db_session, storage).upload_attachments(
            actor=uploader, key=ticket.key, files=[text_file(), text_file("b.txt")], comment_id=None
        )

    assert storage.keys == frozenset()
    assert len(storage.deleted_keys) == 2
    assert count(db_session, TicketAttachment) == attachments_before


def test_removing_a_stored_object_without_storage_does_nothing(db_session: Session) -> None:
    ticket = create_ticket(db_session)
    uploader = create_user(db_session)
    storage = InMemoryFileStorage()
    result = AttachmentService(db_session, storage).upload_attachments(
        actor=uploader, key=ticket.key, files=[text_file()], comment_id=None
    )
    removed = AttachmentService(db_session, storage).delete_attachment(
        actor=uploader, attachment_id=result.items[0].attachment.id
    )

    AttachmentService(db_session, None).remove_stored_object(removed)

    assert len(storage.keys) == 1


@pytest.mark.parametrize("uploads", [1, 5])
def test_listing_attachments_uses_a_fixed_number_of_queries(
    db_session: Session, uploads: int
) -> None:
    ticket: Ticket = create_ticket(db_session)
    storage = InMemoryFileStorage()
    for number in range(uploads):
        AttachmentService(db_session, storage).upload_attachments(
            actor=create_user(db_session),
            key=ticket.key,
            files=[text_file(f"note-{number}.txt")],
            comment_id=None,
        )
    key = ticket.key
    viewer = create_user(db_session)
    db_session.expunge_all()

    with recorded_selects(db_session) as statements:
        listed = AttachmentService(db_session, None).list_attachments(actor=viewer, key=key)
        uploaders = [item.attachment.uploader.email for item in listed]

    assert len(uploaders) == uploads
    # the ticket, and the attachments with their uploaders
    assert len(statements) == 2
