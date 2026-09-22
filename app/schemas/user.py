from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.core.constants import DISPLAY_NAME_MAX_LENGTH
from app.domain.enums import UserStatus
from app.schemas.common import UtcDateTime


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    display_name: str
    avatar_url: str | None
    is_tech_lead: bool
    status: UserStatus
    last_login_at: UtcDateTime | None
    created_at: UtcDateTime


class UserSummaryOut(BaseModel):
    """Compact user shape embedded in other resources."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    display_name: str
    avatar_url: str | None
    status: UserStatus


class InviteUserIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    display_name: str | None = Field(default=None, max_length=DISPLAY_NAME_MAX_LENGTH)


class UpdateUserIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["active", "deactivated"] | None = None
    is_tech_lead: bool | None = None

    @model_validator(mode="after")
    def _requires_a_change(self) -> Self:
        if self.status is None and self.is_tech_lead is None:
            raise ValueError("Provide status or is_tech_lead.")
        return self
