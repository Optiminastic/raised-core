from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.core.constants import COMMENT_BODY_MAX_LENGTH
from app.schemas.common import UtcDateTime
from app.schemas.user import UserSummaryOut
from app.services.comment_service import CommentDetails

CommentBody = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=COMMENT_BODY_MAX_LENGTH),
]


class CommentPermissionsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    can_edit: bool
    can_delete: bool


class CommentOut(BaseModel):
    id: UUID
    author: UserSummaryOut
    body: str
    created_at: UtcDateTime
    edited_at: UtcDateTime | None
    permissions: CommentPermissionsOut

    @classmethod
    def from_details(cls, details: CommentDetails) -> Self:
        comment = details.comment
        return cls(
            id=comment.id,
            author=UserSummaryOut.model_validate(comment.author),
            body=comment.body,
            created_at=comment.created_at,
            edited_at=comment.edited_at,
            permissions=CommentPermissionsOut.model_validate(details.permissions),
        )


class CreateCommentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: CommentBody


class UpdateCommentIn(CreateCommentIn):
    """Same limits as a new comment."""
