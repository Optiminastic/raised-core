from datetime import timedelta

import pytest
from sqlalchemy import UniqueConstraint, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.constants import MAX_ATTACHMENT_BYTES
from app.db.database import Database
from app.models import TicketAttachment, TicketComment
from tests.support.factories import create_ticket

TABLE = TicketAttachment.__table__
EXPECTED_CHECK_CONSTRAINTS = {
    "ck_ticket_attachments_size_bytes_range",
    "ck_ticket_attachments_file_name_length",
}


def new_attachment(session: Session, **overrides: object) -> TicketAttachment:
    ticket = create_ticket(session)
    values: dict[str, object] = {
        "ticket_id": ticket.id,
        "uploader_id": ticket.reporter_id,
        "file_name": "screenshot.png",
        "content_type": "image/png",
        "size_bytes": 1024,
        "storage_key": f"tickets/{ticket.id}/screenshot.png",
        **overrides,
    }
    return TicketAttachment(**values)


def test_model_columns_match_the_migrated_table(migrated_database: Database) -> None:
    inspector = inspect(migrated_database.engine)
    reflected = {column["name"]: column for column in inspector.get_columns(TABLE.name)}

    assert set(reflected) == set(TABLE.columns.keys())
    for column in TABLE.columns:
        assert reflected[column.name]["nullable"] == column.nullable, column.name


def test_model_constraint_names_match_the_migrated_table(migrated_database: Database) -> None:
    inspector = inspect(migrated_database.engine)

    reflected_foreign_keys = {fk["name"] for fk in inspector.get_foreign_keys(TABLE.name)}
    model_foreign_keys = {fk.name for fk in TABLE.foreign_key_constraints}
    reflected_unique = {uq["name"] for uq in inspector.get_unique_constraints(TABLE.name)}
    model_unique = {
        constraint.name
        for constraint in TABLE.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    reflected_checks = {ck["name"] for ck in inspector.get_check_constraints(TABLE.name)}
    indexes = {index["name"] for index in inspector.get_indexes(TABLE.name)}

    assert (
        reflected_foreign_keys
        == model_foreign_keys
        == {
            "fk_ticket_attachments_ticket_id_tickets",
            "fk_ticket_attachments_comment_id_ticket_comments",
            "fk_ticket_attachments_uploader_id_users",
        }
    )
    assert reflected_unique == model_unique == {"uq_ticket_attachments_storage_key"}
    assert reflected_checks == EXPECTED_CHECK_CONSTRAINTS
    assert "ix_ticket_attachments_ticket_id_created_at" in indexes


def test_attachment_round_trips_with_utc_timestamps(db_session: Session) -> None:
    attachment = new_attachment(db_session)
    db_session.add(attachment)
    db_session.commit()
    db_session.expire_all()

    loaded = db_session.get(TicketAttachment, attachment.id)

    assert loaded is not None
    assert loaded.comment_id is None
    assert loaded.deleted_at is None
    assert loaded.uploader.id == attachment.uploader_id
    assert loaded.created_at.utcoffset() == timedelta(0)


def test_attachment_can_reference_a_comment(db_session: Session) -> None:
    attachment = new_attachment(db_session)
    comment = TicketComment(
        ticket_id=attachment.ticket_id, author_id=attachment.uploader_id, body="See file"
    )
    db_session.add(comment)
    db_session.flush()
    attachment.comment_id = comment.id
    db_session.add(attachment)

    db_session.flush()


@pytest.mark.parametrize("size_bytes", [0, MAX_ATTACHMENT_BYTES + 1])
def test_size_must_be_within_the_limit(db_session: Session, size_bytes: int) -> None:
    db_session.add(new_attachment(db_session, size_bytes=size_bytes))

    with pytest.raises(IntegrityError, match="ck_ticket_attachments_size_bytes_range"):
        db_session.flush()


def test_storage_keys_are_unique(db_session: Session) -> None:
    first = new_attachment(db_session, storage_key="tickets/shared/key.png")
    second = new_attachment(db_session, storage_key="tickets/shared/key.png")
    db_session.add_all([first, second])

    with pytest.raises(IntegrityError, match="uq_ticket_attachments_storage_key"):
        db_session.flush()
