"""Assignment Rules: who may assign whom, and which tickets move automatically."""

from uuid import uuid4

import pytest

from app.core.errors import ForbiddenError, ProjectArchivedError, ValidationError
from app.domain.assignment import (
    ReassignmentReason,
    initial_watcher_ids,
    plan_assignment,
    reassigned_statuses,
)
from app.domain.enums import TicketStatus, UserStatus
from app.domain.tickets import TicketAccess, TicketRole

R = TicketRole
S = TicketStatus


def access(*roles: TicketRole, archived: bool = False, active: bool = True) -> TicketAccess:
    return TicketAccess(roles=frozenset(roles), actor_active=active, project_archived=archived)


@pytest.mark.parametrize(
    ("roles", "assignee_status", "assignee_is_member", "adds_membership"),
    [
        ({R.PROJECT_LEAD}, UserStatus.ACTIVE, True, False),
        ({R.PROJECT_LEAD}, UserStatus.INVITED, True, False),
        ({R.TECH_LEAD}, UserStatus.ACTIVE, True, False),
        ({R.TECH_LEAD}, UserStatus.ACTIVE, False, True),
        ({R.TECH_LEAD}, UserStatus.INVITED, False, True),
        ({R.TECH_LEAD, R.PROJECT_LEAD}, UserStatus.ACTIVE, False, True),
        ({R.TECH_LEAD, R.REPORTER}, UserStatus.ACTIVE, False, True),
    ],
)
def test_allowed_assignments(
    roles: set[TicketRole],
    assignee_status: UserStatus,
    assignee_is_member: bool,
    adds_membership: bool,
) -> None:
    result = plan_assignment(
        access(*roles), assignee_status=assignee_status, assignee_is_member=assignee_is_member
    )

    assert result is adds_membership


def test_project_lead_can_assign_only_members() -> None:
    with pytest.raises(ValidationError) as exc_info:
        plan_assignment(
            access(R.PROJECT_LEAD), assignee_status=UserStatus.ACTIVE, assignee_is_member=False
        )

    assert [(item.field, item.message) for item in exc_info.value.fields or []] == [
        ("assignee_id", "Choose a member of this project.")
    ]


@pytest.mark.parametrize("roles", [{R.PROJECT_LEAD}, {R.TECH_LEAD}])
@pytest.mark.parametrize("is_member", [True, False])
def test_deactivated_users_are_never_assignable(roles: set[TicketRole], is_member: bool) -> None:
    with pytest.raises(ValidationError) as exc_info:
        plan_assignment(
            access(*roles), assignee_status=UserStatus.DEACTIVATED, assignee_is_member=is_member
        )

    assert [(item.field, item.message) for item in exc_info.value.fields or []] == [
        ("assignee_id", "This user is deactivated.")
    ]


@pytest.mark.parametrize("roles", [{R.PROJECT_LEAD}, {R.TECH_LEAD}])
def test_unknown_users_are_never_assignable(roles: set[TicketRole]) -> None:
    with pytest.raises(ValidationError) as exc_info:
        plan_assignment(access(*roles), assignee_status=None, assignee_is_member=False)

    assert [(item.field, item.message) for item in exc_info.value.fields or []] == [
        ("assignee_id", "User not found.")
    ]


def test_permission_is_checked_before_the_assignee() -> None:
    with pytest.raises(ForbiddenError):
        plan_assignment(access(R.REPORTER), assignee_status=None, assignee_is_member=False)


@pytest.mark.parametrize("roles", [set(), {R.REPORTER}, {R.ASSIGNEE}, {R.REPORTER, R.ASSIGNEE}])
def test_only_leads_can_assign(roles: set[TicketRole]) -> None:
    with pytest.raises(ForbiddenError) as exc_info:
        plan_assignment(access(*roles), assignee_status=UserStatus.ACTIVE, assignee_is_member=True)

    assert exc_info.value.detail == "Only the project lead or the tech lead can assign this ticket."


def test_deactivated_leads_cannot_assign() -> None:
    with pytest.raises(ForbiddenError):
        plan_assignment(
            access(R.TECH_LEAD, active=False),
            assignee_status=UserStatus.ACTIVE,
            assignee_is_member=True,
        )


def test_assigning_in_an_archived_project_is_rejected() -> None:
    with pytest.raises(ProjectArchivedError):
        plan_assignment(
            access(R.TECH_LEAD, archived=True),
            assignee_status=UserStatus.ACTIVE,
            assignee_is_member=True,
        )


# reason -> statuses whose tickets move to the (new) project lead.
REASSIGNED = {
    ReassignmentReason.LEAD_CHANGED: {S.OPEN},
    ReassignmentReason.MEMBER_REMOVED: {S.OPEN, S.IN_PROGRESS, S.REOPENED},
    ReassignmentReason.USER_DEACTIVATED: {S.OPEN, S.IN_PROGRESS, S.REOPENED},
}


@pytest.mark.parametrize("reason", list(ReassignmentReason))
@pytest.mark.parametrize("status", list(TicketStatus))
def test_reassigned_statuses(reason: ReassignmentReason, status: TicketStatus) -> None:
    assert (status in reassigned_statuses(reason)) is (status in REASSIGNED[reason])


def test_reporter_and_assignee_watch_a_new_ticket() -> None:
    reporter_id, lead_id = uuid4(), uuid4()

    assert initial_watcher_ids(reporter_id=reporter_id, assignee_id=lead_id) == (
        reporter_id,
        lead_id,
    )


def test_a_lead_reporting_in_their_own_project_watches_once() -> None:
    lead_id = uuid4()

    assert initial_watcher_ids(reporter_id=lead_id, assignee_id=lead_id) == (lead_id,)
