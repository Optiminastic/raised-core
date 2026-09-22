"""Ticket permissions. The backend is the single source of truth; the frontend reads the result."""

from dataclasses import dataclass

from app.core.errors import ForbiddenError
from app.domain.enums import HistoryField, TicketAction, TicketStatus
from app.domain.tickets import (
    TicketAccess,
    TicketEdits,
    TicketRole,
    ensure_project_not_archived,
    ensure_role,
    holds_any_role,
)
from app.domain.workflow import allowed_transitions

EDIT_ROLES = frozenset(
    {TicketRole.REPORTER, TicketRole.ASSIGNEE, TicketRole.PROJECT_LEAD, TicketRole.TECH_LEAD}
)
PRIORITY_ROLES = frozenset({TicketRole.ASSIGNEE, TicketRole.PROJECT_LEAD, TicketRole.TECH_LEAD})
ASSIGN_ROLES = frozenset({TicketRole.PROJECT_LEAD, TicketRole.TECH_LEAD})
DELETE_ROLES = frozenset({TicketRole.TECH_LEAD})

EDIT_FORBIDDEN_DETAIL = (
    "Only the reporter, the assignee, the project lead, or the tech lead can edit this ticket."
)
PRIORITY_FORBIDDEN_DETAIL = (
    "Only the assignee, the project lead, or the tech lead can change the priority."
)
ASSIGN_FORBIDDEN_DETAIL = "Only the project lead or the tech lead can assign this ticket."
DELETE_FORBIDDEN_DETAIL = "Only the tech lead can delete tickets."
COMMENT_FORBIDDEN_DETAIL = "Only active users can comment."


@dataclass(frozen=True)
class TicketPermissions:
    can_edit: bool
    can_change_priority: bool
    can_assign: bool
    can_comment: bool
    can_attach: bool
    can_delete: bool
    transitions: tuple[TicketAction, ...]


def _allowed(access: TicketAccess, roles: frozenset[TicketRole]) -> bool:
    return holds_any_role(access, roles) and not access.project_archived


def can_edit(access: TicketAccess) -> bool:
    return _allowed(access, EDIT_ROLES)


def can_change_priority(access: TicketAccess) -> bool:
    return _allowed(access, PRIORITY_ROLES)


def can_assign(access: TicketAccess) -> bool:
    return _allowed(access, ASSIGN_ROLES)


def can_comment(access: TicketAccess) -> bool:
    return access.actor_active and not access.project_archived


def can_attach(access: TicketAccess) -> bool:
    """Adding attachments follows the comment rule."""
    return can_comment(access)


def can_delete(access: TicketAccess) -> bool:
    return _allowed(access, DELETE_ROLES)


def ticket_permissions(access: TicketAccess, status: TicketStatus) -> TicketPermissions:
    return TicketPermissions(
        can_edit=can_edit(access),
        can_change_priority=can_change_priority(access),
        can_assign=can_assign(access),
        can_comment=can_comment(access),
        can_attach=can_attach(access),
        can_delete=can_delete(access),
        transitions=allowed_transitions(access, status),
    )


def ensure_can_edit(access: TicketAccess, edits: TicketEdits) -> None:
    """Every field that was sent needs permission, even when its value does not change."""
    for field in edits.provided_fields():
        if field == HistoryField.PRIORITY:
            roles, detail = PRIORITY_ROLES, PRIORITY_FORBIDDEN_DETAIL
        else:
            roles, detail = EDIT_ROLES, EDIT_FORBIDDEN_DETAIL
        if not holds_any_role(access, roles):
            raise ForbiddenError(detail)
    ensure_project_not_archived(access)


def ensure_can_comment(access: TicketAccess) -> None:
    if not access.actor_active:
        raise ForbiddenError(COMMENT_FORBIDDEN_DETAIL)
    ensure_project_not_archived(access)


def ensure_can_delete(access: TicketAccess) -> None:
    ensure_role(access, DELETE_ROLES, forbidden_detail=DELETE_FORBIDDEN_DETAIL)
