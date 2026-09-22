from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core.constants import (
    PROJECT_DESCRIPTION_MAX_LENGTH,
    PROJECT_KEY_MAX_LENGTH,
    PROJECT_NAME_MAX_LENGTH,
)
from app.schemas.common import UtcDateTime
from app.schemas.user import UserSummaryOut
from app.services.project_service import ProjectDetails

ProjectKey = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=PROJECT_KEY_MAX_LENGTH)
]
ProjectName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=PROJECT_NAME_MAX_LENGTH),
]
ProjectDescription = Annotated[str, Field(max_length=PROJECT_DESCRIPTION_MAX_LENGTH)]


class ProjectPermissionsOut(BaseModel):
    can_edit: bool
    can_manage_members: bool


class ProjectOut(BaseModel):
    id: UUID
    key: str
    name: str
    description: str | None
    lead: UserSummaryOut
    member_count: int
    open_ticket_count: int
    archived_at: UtcDateTime | None
    created_at: UtcDateTime
    updated_at: UtcDateTime
    permissions: ProjectPermissionsOut

    @classmethod
    def from_details(cls, details: ProjectDetails) -> Self:
        project = details.project
        return cls(
            id=project.id,
            key=project.key,
            name=project.name,
            description=project.description,
            lead=UserSummaryOut.model_validate(project.lead),
            member_count=details.member_count,
            open_ticket_count=details.open_ticket_count,
            archived_at=project.archived_at,
            created_at=project.created_at,
            updated_at=project.updated_at,
            permissions=ProjectPermissionsOut(
                can_edit=details.can_edit, can_manage_members=details.can_manage_members
            ),
        )


class CreateProjectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: ProjectKey
    name: ProjectName
    description: ProjectDescription | None = None
    lead_id: UUID


class UpdateProjectIn(BaseModel):
    """Send only the fields to change; `description: null` clears the description."""

    model_config = ConfigDict(extra="forbid")

    name: ProjectName | None = None
    description: ProjectDescription | None = None
    lead_id: UUID | None = None
    archived: bool | None = None

    @model_validator(mode="after")
    def _requires_a_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to change.")
        return self


class AddProjectMemberIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID


class ProjectMemberOut(BaseModel):
    """Built from MemberDetails."""

    model_config = ConfigDict(from_attributes=True)

    user: UserSummaryOut
    is_lead: bool
    added_at: UtcDateTime
