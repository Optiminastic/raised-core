"""Pure ticket rules: keys, who a user is to a ticket, edits, history values, and list filters."""

import re
from collections.abc import Iterable
from dataclasses import dataclass, fields, replace
from enum import StrEnum
from uuid import UUID

from app.core.errors import (
    FieldError,
    ForbiddenError,
    ProjectArchivedError,
    TicketConflictError,
    ValidationError,
)
from app.domain.enums import (
    HistoryField,
    TicketPriority,
    TicketStatus,
    TicketType,
    UserStatus,
)
from app.domain.projects import normalize_project_key

UNRESOLVED_STATUSES = frozenset(
    {TicketStatus.OPEN, TicketStatus.IN_PROGRESS, TicketStatus.REOPENED}
)

# Ascending sort orders from the tickets contract; descending reverses them.
PRIORITY_SORT_ORDER = (
    TicketPriority.URGENT,
    TicketPriority.HIGH,
    TicketPriority.MEDIUM,
    TicketPriority.LOW,
)
STATUS_SORT_ORDER = (
    TicketStatus.OPEN,
    TicketStatus.REOPENED,
    TicketStatus.IN_PROGRESS,
    TicketStatus.RESOLVED,
    TicketStatus.CLOSED,
)

TICKET_KEY_SEPARATOR = "-"
# A project key in any case, a dash, and a ticket number (tickets contract).
TICKET_KEY_PATTERN = re.compile(r"([A-Za-z][A-Za-z0-9]{1,9})-([0-9]+)")
FIRST_TICKET_NUMBER = 1
FIRST_TICKET_VERSION = 1
# Ticket numbers are PostgreSQL INTEGER values; larger numbers cannot exist.
MAX_TICKET_NUMBER = 2**31 - 1

ME_FILTER = "me"
PERSON_FILTER_MESSAGE = "Use me or a user id."


class TicketRole(StrEnum):
    REPORTER = "reporter"
    ASSIGNEE = "assignee"
    PROJECT_LEAD = "project_lead"
    TECH_LEAD = "tech_lead"
    SYSTEM = "system"


@dataclass(frozen=True)
class TicketAccess:
    """Everything the permission and workflow rules need to know about one user and one ticket."""

    roles: frozenset[TicketRole]
    actor_active: bool
    project_archived: bool


@dataclass(frozen=True)
class TicketFields:
    title: str
    description: str
    type: TicketType
    priority: TicketPriority


@dataclass(frozen=True)
class TicketEdits:
    """Requested edits; None means the field was not sent."""

    title: str | None = None
    description: str | None = None
    type: TicketType | None = None
    priority: TicketPriority | None = None

    def provided_fields(self) -> list[HistoryField]:
        return [
            HistoryField(item.name) for item in fields(self) if getattr(self, item.name) is not None
        ]


@dataclass(frozen=True)
class FieldChange:
    field: HistoryField
    old_value: str | None
    new_value: str | None


@dataclass(frozen=True)
class TicketSearch:
    text: str
    key: tuple[str, int] | None


@dataclass(frozen=True)
class TicketListFilters:
    """Ticket list filters; empty tuples and None mean "any"."""

    project_keys: tuple[str, ...] = ()
    statuses: tuple[TicketStatus, ...] = ()
    types: tuple[TicketType, ...] = ()
    priorities: tuple[TicketPriority, ...] = ()
    assignee_id: UUID | None = None
    reporter_id: UUID | None = None
    watcher_id: UUID | None = None
    search: TicketSearch | None = None


def format_ticket_key(project_key: str, number: int) -> str:
    return f"{project_key}{TICKET_KEY_SEPARATOR}{number}"


def parse_ticket_key(value: str) -> tuple[str, int] | None:
    """Split a key such as `avr-42` into (`AVR`, 42); None when it cannot name a ticket."""
    match = TICKET_KEY_PATTERN.fullmatch(value)
    if match is None:
        return None
    number = int(match.group(2))
    if not FIRST_TICKET_NUMBER <= number <= MAX_TICKET_NUMBER:
        return None
    return normalize_project_key(match.group(1)), number


def ticket_access(
    *,
    actor_id: UUID,
    actor_is_tech_lead: bool,
    actor_status: UserStatus,
    reporter_id: UUID,
    assignee_id: UUID,
    project_lead_id: UUID,
    project_archived: bool,
) -> TicketAccess:
    role_checks = {
        TicketRole.REPORTER: actor_id == reporter_id,
        TicketRole.ASSIGNEE: actor_id == assignee_id,
        TicketRole.PROJECT_LEAD: actor_id == project_lead_id,
        TicketRole.TECH_LEAD: actor_is_tech_lead,
    }
    return TicketAccess(
        roles=frozenset(role for role, holds in role_checks.items() if holds),
        actor_active=actor_status == UserStatus.ACTIVE,
        project_archived=project_archived,
    )


def holds_any_role(access: TicketAccess, roles: frozenset[TicketRole]) -> bool:
    """True when an active actor holds one of the roles; archiving is checked separately."""
    return access.actor_active and not access.roles.isdisjoint(roles)


def ensure_project_not_archived(access: TicketAccess) -> None:
    if access.project_archived:
        raise ProjectArchivedError()


def ensure_role(
    access: TicketAccess, roles: frozenset[TicketRole], *, forbidden_detail: str
) -> None:
    """Missing permission is reported before an archived project, as for project members."""
    if not holds_any_role(access, roles):
        raise ForbiddenError(forbidden_detail)
    ensure_project_not_archived(access)


def normalize_ticket_description(description: str) -> str:
    """Trailing whitespace is dropped; leading spaces stay because they matter in markdown."""
    return description.rstrip()


def normalize_comment_body(body: str | None) -> str | None:
    """Trimmed comment text; blank text means no comment."""
    if body is None:
        return None
    return body.strip() or None


def history_value(value: object) -> str | None:
    """History stores ids for user fields and raw values otherwise."""
    return None if value is None else str(value)


def changed_fields(values: Iterable[tuple[HistoryField, object, object]]) -> list[FieldChange]:
    return [
        FieldChange(field, history_value(before), history_value(after))
        for field, before, after in values
        if before != after
    ]


def apply_edits(current: TicketFields, edits: TicketEdits) -> TicketFields:
    requested = {
        item.name: getattr(edits, item.name)
        for item in fields(edits)
        if getattr(edits, item.name) is not None
    }
    return replace(current, **requested)


def edit_changes(before: TicketFields, after: TicketFields) -> list[FieldChange]:
    return changed_fields(
        (HistoryField(item.name), getattr(before, item.name), getattr(after, item.name))
        for item in fields(before)
    )


def ensure_current_version(*, current: int, expected: int) -> None:
    if current != expected:
        raise TicketConflictError()


def resolve_person_filter(value: str | None, *, viewer_id: UUID, field: str) -> UUID | None:
    """`me` means the viewer; anything else must be a user id."""
    if value is None:
        return None
    cleaned = value.strip()
    if cleaned.lower() == ME_FILTER:
        return viewer_id
    try:
        return UUID(cleaned)
    except ValueError as exc:
        raise ValidationError([FieldError(field, PERSON_FILTER_MESSAGE)]) from exc


def build_search(query: str | None) -> TicketSearch | None:
    text = (query or "").strip()
    if not text:
        return None
    return TicketSearch(text=text, key=parse_ticket_key(text))
