from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core.constants import (
    COMMENT_BODY_MAX_LENGTH,
    TICKET_DESCRIPTION_MAX_LENGTH,
    TICKET_TITLE_MAX_LENGTH,
)
from app.domain.enums import (
    HistoryField,
    TicketAction,
    TicketPriority,
    TicketResolution,
    TicketStatus,
    TicketType,
)
from app.domain.tickets import FIRST_TICKET_VERSION
from app.models import Ticket
from app.schemas.common import UtcDateTime
from app.schemas.project import ProjectKey
from app.schemas.user import UserSummaryOut
from app.services.ticket_service import HistoryEntryDetails, TicketDetails

TicketTitle = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=TICKET_TITLE_MAX_LENGTH),
]
TicketDescription = Annotated[str, Field(max_length=TICKET_DESCRIPTION_MAX_LENGTH)]
TicketVersion = Annotated[int, Field(ge=FIRST_TICKET_VERSION)]
# Blank is allowed here; the workflow decides whether a comment is required.
TransitionComment = Annotated[str, Field(max_length=COMMENT_BODY_MAX_LENGTH)]


class TicketProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    key: str
    name: str


class TicketPermissionsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    can_edit: bool
    can_change_priority: bool
    can_assign: bool
    can_comment: bool
    can_attach: bool
    can_delete: bool
    transitions: list[TicketAction]


class TicketSummaryOut(BaseModel):
    """List item. Built from a Ticket whose project and people are loaded."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    key: str
    project: TicketProjectOut
    title: str
    type: TicketType
    priority: TicketPriority
    status: TicketStatus
    resolution: TicketResolution | None
    reporter: UserSummaryOut
    assignee: UserSummaryOut
    created_at: UtcDateTime
    updated_at: UtcDateTime
    resolved_at: UtcDateTime | None


class TicketDetailOut(TicketSummaryOut):
    description: str
    watcher_count: int
    is_watching: bool
    comment_count: int
    attachment_count: int
    version: int
    closed_at: UtcDateTime | None
    permissions: TicketPermissionsOut

    @classmethod
    def from_details(cls, details: TicketDetails) -> Self:
        ticket: Ticket = details.ticket
        summary = TicketSummaryOut.model_validate(ticket)
        return cls(
            **summary.model_dump(),
            description=ticket.description,
            watcher_count=details.watcher_count,
            is_watching=details.is_watching,
            comment_count=details.comment_count,
            attachment_count=details.attachment_count,
            version=ticket.version,
            closed_at=ticket.closed_at,
            permissions=TicketPermissionsOut.model_validate(details.permissions),
        )


class TicketHistoryEntryOut(BaseModel):
    """`old_user` and `new_user` are set only for assignee entries."""

    id: UUID
    field: HistoryField
    old_value: str | None
    new_value: str | None
    actor: UserSummaryOut | None
    old_user: UserSummaryOut | None
    new_user: UserSummaryOut | None
    created_at: UtcDateTime

    @classmethod
    def from_details(cls, details: HistoryEntryDetails) -> Self:
        entry = details.history
        return cls(
            id=entry.id,
            field=entry.field,
            old_value=entry.old_value,
            new_value=entry.new_value,
            actor=_summary(entry.actor),
            old_user=_summary(details.old_user),
            new_user=_summary(details.new_user),
            created_at=entry.created_at,
        )


def _summary(user: object | None) -> UserSummaryOut | None:
    return None if user is None else UserSummaryOut.model_validate(user)


class CreateTicketIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_key: ProjectKey
    title: TicketTitle
    description: TicketDescription = ""
    type: TicketType
    priority: TicketPriority = TicketPriority.MEDIUM


class UpdateTicketIn(BaseModel):
    """Send only the fields to change, with the version the client last saw."""

    model_config = ConfigDict(extra="forbid")

    title: TicketTitle | None = None
    description: TicketDescription | None = None
    type: TicketType | None = None
    priority: TicketPriority | None = None
    version: TicketVersion

    @model_validator(mode="after")
    def _requires_a_change(self) -> Self:
        if all(value is None for value in (self.title, self.description, self.type, self.priority)):
            raise ValueError("Provide at least one of title, description, type, or priority.")
        return self


class AssignTicketIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignee_id: UUID
    version: TicketVersion


class TransitionTicketIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: TicketAction
    resolution: TicketResolution | None = None
    comment: TransitionComment | None = None
    version: TicketVersion
