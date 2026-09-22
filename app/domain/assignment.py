"""Assignment Rules: manual assignment checks and which tickets move automatically."""

from enum import StrEnum
from uuid import UUID

from app.core.errors import FieldError, ValidationError
from app.domain.enums import TicketStatus, UserStatus
from app.domain.permissions import ASSIGN_FORBIDDEN_DETAIL, ASSIGN_ROLES
from app.domain.projects import can_join_project
from app.domain.tickets import UNRESOLVED_STATUSES, TicketAccess, TicketRole, ensure_role

ASSIGNEE_ID_FIELD = "assignee_id"
NOT_A_MEMBER_MESSAGE = "Choose a member of this project."
ASSIGNEE_NOT_FOUND_MESSAGE = "User not found."
ASSIGNEE_DEACTIVATED_MESSAGE = "This user is deactivated."


class ReassignmentReason(StrEnum):
    LEAD_CHANGED = "lead_changed"
    MEMBER_REMOVED = "member_removed"
    USER_DEACTIVATED = "user_deactivated"


REASSIGNED_STATUSES: dict[ReassignmentReason, frozenset[TicketStatus]] = {
    # Only untouched work follows the lead; tickets already in flight keep their assignee.
    ReassignmentReason.LEAD_CHANGED: frozenset({TicketStatus.OPEN}),
    ReassignmentReason.MEMBER_REMOVED: UNRESOLVED_STATUSES,
    ReassignmentReason.USER_DEACTIVATED: UNRESOLVED_STATUSES,
}


def plan_assignment(
    access: TicketAccess, *, assignee_status: UserStatus | None, assignee_is_member: bool
) -> bool:
    """Check a manual assignment; True means the assignee must first join the project.

    `assignee_status` is None when no such user exists.
    """
    ensure_role(access, ASSIGN_ROLES, forbidden_detail=ASSIGN_FORBIDDEN_DETAIL)
    if assignee_status is None:
        raise ValidationError([FieldError(ASSIGNEE_ID_FIELD, ASSIGNEE_NOT_FOUND_MESSAGE)])
    if not can_join_project(assignee_status):
        raise ValidationError([FieldError(ASSIGNEE_ID_FIELD, ASSIGNEE_DEACTIVATED_MESSAGE)])
    if assignee_is_member:
        return False
    if TicketRole.TECH_LEAD in access.roles:
        return True
    raise ValidationError([FieldError(ASSIGNEE_ID_FIELD, NOT_A_MEMBER_MESSAGE)])


def reassigned_statuses(reason: ReassignmentReason) -> frozenset[TicketStatus]:
    return REASSIGNED_STATUSES[reason]


def initial_watcher_ids(*, reporter_id: UUID, assignee_id: UUID) -> tuple[UUID, ...]:
    """The reporter and the assignee watch a new ticket; one person watches once."""
    return tuple(dict.fromkeys((reporter_id, assignee_id)))
