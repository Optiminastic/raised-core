"""Pure project rules: key format, membership eligibility, permissions, and archiving."""

import re
from datetime import datetime
from uuid import UUID

from app.core.errors import (
    CannotRemoveProjectLeadError,
    ProjectArchivedError,
    UserIsProjectLeadError,
)
from app.domain.enums import UserStatus

# Same rule as the database CHECK: a capital letter, then 1 to 9 capital letters or digits.
PROJECT_KEY_PATTERN = re.compile(r"[A-Z][A-Z0-9]{1,9}")
PROJECT_KEY_FORMAT_MESSAGE = "Use 2 to 10 capital letters or digits, starting with a letter."

JOINABLE_STATUSES = frozenset({UserStatus.ACTIVE, UserStatus.INVITED})
PROJECT_KEY_SEPARATOR = ", "


def normalize_project_key(key: str) -> str:
    return key.strip().upper()


def is_valid_project_key(key: str) -> bool:
    return PROJECT_KEY_PATTERN.fullmatch(key) is not None


def normalize_description(description: str | None) -> str | None:
    """Trimmed description; blank text means no description."""
    if description is None:
        return None
    return description.strip() or None


def can_join_project(status: UserStatus) -> bool:
    return status in JOINABLE_STATUSES


def can_edit_project(*, actor_is_tech_lead: bool) -> bool:
    return actor_is_tech_lead


def can_manage_members(*, actor_id: UUID, actor_is_tech_lead: bool, lead_id: UUID) -> bool:
    return actor_is_tech_lead or actor_id == lead_id


def ensure_project_active(archived_at: datetime | None) -> None:
    if archived_at is not None:
        raise ProjectArchivedError()


def ensure_member_removable(*, user_id: UUID, lead_id: UUID) -> None:
    if user_id == lead_id:
        raise CannotRemoveProjectLeadError()


def ensure_not_leading_projects(*, display_name: str, led_project_keys: list[str]) -> None:
    if led_project_keys:
        keys = PROJECT_KEY_SEPARATOR.join(led_project_keys)
        raise UserIsProjectLeadError(f"{display_name} leads {keys}. Choose a new lead first.")


def next_archived_at(*, current: datetime | None, archive: bool, now: datetime) -> datetime | None:
    """Archiving an archived project keeps the original timestamp; restoring clears it."""
    if not archive:
        return None
    return current or now
