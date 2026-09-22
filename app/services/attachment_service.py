"""Ticket attachments: list, upload, download links, and soft delete.

An upload keeps all of its accepted files or none of them: every file is stored before any row
is written, and a storage or database failure removes the objects already stored (best effort).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import BinaryIO
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.core.clock import Clock, utc_now
from app.core.constants import (
    BYTES_PER_MEBIBYTE,
    MAX_ATTACHMENT_BYTES,
    MAX_FILES_PER_UPLOAD,
    PRESIGNED_URL_TTL_SECONDS,
)
from app.core.errors import FieldError, NotFoundError, ValidationError
from app.core.logging import get_logger
from app.domain.attachment_permissions import (
    AttachmentPermissions,
    attachment_permissions,
    ensure_can_attach,
    ensure_can_delete_attachment,
)
from app.domain.enums import HistoryField
from app.domain.tickets import TicketAccess
from app.integrations.storage.attachment_policy import (
    AttachmentCheck,
    AttachmentRejection,
    attachment_storage_key,
    is_inline_type,
    validate_attachment,
)
from app.integrations.storage.base import FileStorage
from app.integrations.storage.errors import StorageUnavailableError
from app.models import Ticket, TicketAttachment, TicketHistory, User
from app.repositories.attachment_repository import AttachmentRepository
from app.repositories.comment_repository import CommentRepository
from app.repositories.ticket_history_repository import TicketHistoryRepository
from app.repositories.ticket_repository import TicketRepository
from app.services.ticket_lookup import access_to, require_ticket

logger = get_logger("attachments")

ATTACHMENT_NOT_FOUND_DETAIL = "Attachment not found."
FILES_FIELD = "files"
COMMENT_ID_FIELD = "comment_id"
MIN_FILES_PER_UPLOAD = 1
FILE_COUNT_MESSAGE = f"Upload {MIN_FILES_PER_UPLOAD} to {MAX_FILES_PER_UPLOAD} files at a time."
COMMENT_NOT_ON_TICKET_MESSAGE = "Choose one of your comments on this ticket."

REJECTION_DETAILS = MappingProxyType(
    {
        AttachmentRejection.TOO_LARGE: (
            f"Files can be at most {MAX_ATTACHMENT_BYTES // BYTES_PER_MEBIBYTE} MB."
        ),
        AttachmentRejection.TYPE_NOT_ALLOWED: "This file type is not allowed.",
        AttachmentRejection.EMPTY: "This file is empty.",
    }
)


@dataclass(frozen=True)
class IncomingFile:
    """One uploaded file; `data` is positioned at its start and holds `size_bytes` bytes."""

    file_name: str
    content_type: str | None
    data: BinaryIO
    size_bytes: int


@dataclass(frozen=True)
class AttachmentDetails:
    """An attachment and what the viewer may do with it."""

    attachment: TicketAttachment
    opens_inline: bool
    permissions: AttachmentPermissions


@dataclass(frozen=True)
class RejectedFile:
    file_name: str
    error: AttachmentRejection
    detail: str


@dataclass(frozen=True)
class UploadResult:
    ticket: Ticket
    items: list[AttachmentDetails]
    errors: list[RejectedFile]


@dataclass(frozen=True)
class RemovedAttachment:
    """A soft-deleted attachment whose stored object is removed after the response."""

    attachment_id: UUID
    storage_key: str


class AttachmentService:
    def __init__(
        self, session: Session, storage: FileStorage | None, clock: Clock = utc_now
    ) -> None:
        """`storage` is None when file storage is not configured."""
        self._session = session
        self._storage = storage
        self._tickets = TicketRepository(session)
        self._attachments = AttachmentRepository(session)
        self._comments = CommentRepository(session)
        self._history = TicketHistoryRepository(session)
        self._clock = clock

    def list_attachments(self, *, actor: User, key: str) -> list[AttachmentDetails]:
        """Oldest first. Works without storage."""
        ticket = require_ticket(self._tickets, key)
        access = access_to(ticket, actor)
        return [
            _details(attachment, access, actor)
            for attachment in self._attachments.list_for_ticket(ticket.id)
        ]

    def upload_attachments(
        self, *, actor: User, key: str, files: Sequence[IncomingFile], comment_id: UUID | None
    ) -> UploadResult:
        """Each file is checked on its own; rejected files are reported, not raised."""
        _ensure_file_count(len(files))
        ticket = require_ticket(self._tickets, key)
        access = access_to(ticket, actor)
        ensure_can_attach(access)
        self._ensure_own_comment_on_ticket(comment_id, ticket=ticket, actor=actor)
        storage = self._require_storage()

        checked = [
            (
                incoming,
                validate_attachment(incoming.file_name, incoming.content_type, incoming.size_bytes),
            )
            for incoming in files
        ]
        accepted = [(incoming, check) for incoming, check in checked if check.allowed]
        stored = self._store(storage, ticket, actor, comment_id, accepted)
        return UploadResult(
            ticket=ticket,
            items=[_details(attachment, access, actor) for attachment in stored],
            errors=[_rejected(check) for _, check in checked if not check.allowed],
        )

    def download_url(self, *, attachment_id: UUID) -> str:
        """A short-lived link; images, videos, and PDFs open inline, anything else downloads."""
        attachment = self._require_attachment(attachment_id)
        storage = self._require_storage()
        return storage.presigned_download_url(
            attachment.storage_key,
            file_name=attachment.file_name,
            content_type=attachment.content_type,
            inline=is_inline_type(attachment.content_type),
            expires_in_seconds=PRESIGNED_URL_TTL_SECONDS,
        )

    def delete_attachment(self, *, actor: User, attachment_id: UUID) -> RemovedAttachment:
        """Soft delete; pass the result to `remove_stored_object` after the response."""
        attachment = self._require_attachment(attachment_id, for_update=True)
        ticket = attachment.ticket
        ensure_can_delete_attachment(
            access_to(ticket, actor), is_uploader=attachment.uploader_id == actor.id
        )
        self._require_storage()
        attachment.deleted_at = self._clock()
        self._history.add(
            [
                TicketHistory(
                    ticket_id=ticket.id,
                    actor_id=actor.id,
                    field=HistoryField.ATTACHMENT_REMOVED,
                    old_value=attachment.file_name,
                )
            ]
        )
        self._tickets.touch(ticket.id)
        self._session.commit()
        return RemovedAttachment(attachment_id=attachment.id, storage_key=attachment.storage_key)

    def remove_stored_object(self, removed: RemovedAttachment) -> None:
        """Runs as a background task; a failure leaves an orphaned object and is only logged."""
        if self._storage is None:
            return
        try:
            self._storage.delete(removed.storage_key)
        except StorageUnavailableError:
            logger.warning(
                "Could not remove the stored file of attachment %s", removed.attachment_id
            )

    def _store(
        self,
        storage: FileStorage,
        ticket: Ticket,
        actor: User,
        comment_id: UUID | None,
        accepted: Sequence[tuple[IncomingFile, AttachmentCheck]],
    ) -> list[TicketAttachment]:
        stored_keys: list[str] = []
        attachments: list[TicketAttachment] = []
        try:
            for incoming, check in accepted:
                attachment = _new_attachment(ticket, actor, comment_id, check, incoming.size_bytes)
                storage.put(
                    attachment.storage_key,
                    incoming.data,
                    content_type=attachment.content_type,
                    size_bytes=attachment.size_bytes,
                )
                stored_keys.append(attachment.storage_key)
                attachments.append(attachment)
            if attachments:
                self._record_added(ticket, actor, attachments)
            self._session.commit()
        except Exception:
            self._session.rollback()
            self._remove_quietly(storage, ticket.id, stored_keys)
            raise
        return attachments

    def _record_added(
        self, ticket: Ticket, actor: User, attachments: Sequence[TicketAttachment]
    ) -> None:
        self._attachments.add_all(attachments)
        self._history.add(
            TicketHistory(
                ticket_id=ticket.id,
                actor_id=actor.id,
                field=HistoryField.ATTACHMENT_ADDED,
                new_value=attachment.file_name,
            )
            for attachment in attachments
        )
        self._tickets.touch(ticket.id)

    def _remove_quietly(self, storage: FileStorage, ticket_id: UUID, keys: Sequence[str]) -> None:
        for key in keys:
            try:
                storage.delete(key)
            except StorageUnavailableError:
                logger.warning("Could not remove a stored file of a failed upload on %s", ticket_id)

    def _ensure_own_comment_on_ticket(
        self, comment_id: UUID | None, *, ticket: Ticket, actor: User
    ) -> None:
        if comment_id is None:
            return
        comment = self._comments.get(comment_id)
        if comment is None or comment.ticket_id != ticket.id or comment.author_id != actor.id:
            raise ValidationError([FieldError(COMMENT_ID_FIELD, COMMENT_NOT_ON_TICKET_MESSAGE)])

    def _require_attachment(
        self, attachment_id: UUID, *, for_update: bool = False
    ) -> TicketAttachment:
        attachment = self._attachments.get(attachment_id, for_update=for_update)
        if attachment is None:
            raise NotFoundError(ATTACHMENT_NOT_FOUND_DETAIL)
        return attachment

    def _require_storage(self) -> FileStorage:
        if self._storage is None:
            raise StorageUnavailableError()
        return self._storage


def _ensure_file_count(count: int) -> None:
    if not MIN_FILES_PER_UPLOAD <= count <= MAX_FILES_PER_UPLOAD:
        raise ValidationError([FieldError(FILES_FIELD, FILE_COUNT_MESSAGE)])


def _new_attachment(
    ticket: Ticket,
    uploader: User,
    comment_id: UUID | None,
    check: AttachmentCheck,
    size_bytes: int,
) -> TicketAttachment:
    """`check` must be an allowed file, which always carries its canonical content type."""
    attachment_id = uuid4()
    return TicketAttachment(
        id=attachment_id,
        ticket_id=ticket.id,
        comment_id=comment_id,
        uploader=uploader,
        file_name=check.file_name,
        content_type=check.content_type,
        size_bytes=size_bytes,
        storage_key=attachment_storage_key(ticket.id, attachment_id, check.file_name),
    )


def _rejected(check: AttachmentCheck) -> RejectedFile:
    reason = AttachmentRejection(check.reason)
    return RejectedFile(file_name=check.file_name, error=reason, detail=REJECTION_DETAILS[reason])


def _details(attachment: TicketAttachment, access: TicketAccess, actor: User) -> AttachmentDetails:
    return AttachmentDetails(
        attachment=attachment,
        opens_inline=is_inline_type(attachment.content_type),
        permissions=attachment_permissions(access, is_uploader=attachment.uploader_id == actor.id),
    )
