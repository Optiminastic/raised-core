from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.integrations.storage.attachment_policy import AttachmentRejection
from app.schemas.common import UtcDateTime
from app.schemas.user import UserSummaryOut
from app.services.attachment_service import AttachmentDetails, RejectedFile, UploadResult


class AttachmentPermissionsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    can_delete: bool


class AttachmentOut(BaseModel):
    id: UUID
    file_name: str
    content_type: str
    size_bytes: int
    uploader: UserSummaryOut
    comment_id: UUID | None
    created_at: UtcDateTime
    opens_inline: bool
    permissions: AttachmentPermissionsOut

    @classmethod
    def from_details(cls, details: AttachmentDetails) -> Self:
        attachment = details.attachment
        return cls(
            id=attachment.id,
            file_name=attachment.file_name,
            content_type=attachment.content_type,
            size_bytes=attachment.size_bytes,
            uploader=UserSummaryOut.model_validate(attachment.uploader),
            comment_id=attachment.comment_id,
            created_at=attachment.created_at,
            opens_inline=details.opens_inline,
            permissions=AttachmentPermissionsOut.model_validate(details.permissions),
        )


class AttachmentListOut(BaseModel):
    """All attachments of a ticket, oldest first, without pagination."""

    items: list[AttachmentOut]


class AttachmentErrorOut(BaseModel):
    """A file that was not attached; `file_name` is the sanitized name."""

    model_config = ConfigDict(from_attributes=True)

    file_name: str
    error: AttachmentRejection
    detail: str


class AttachmentUploadOut(BaseModel):
    items: list[AttachmentOut]
    errors: list[AttachmentErrorOut]

    @classmethod
    def from_result(cls, result: UploadResult) -> Self:
        return cls(
            items=[AttachmentOut.from_details(details) for details in result.items],
            errors=[_error(rejected) for rejected in result.errors],
        )


def _error(rejected: RejectedFile) -> AttachmentErrorOut:
    return AttachmentErrorOut.model_validate(rejected)
