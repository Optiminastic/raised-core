"""The Permissions table for tickets, across every kind of viewer."""

from uuid import UUID, uuid4

import pytest

from app.core.errors import ForbiddenError, ProjectArchivedError
from app.domain.enums import TicketAction, TicketPriority, TicketStatus, UserStatus
from app.domain.permissions import (
    TicketPermissions,
    can_assign,
    can_change_priority,
    can_comment,
    can_delete,
    can_edit,
    ensure_can_comment,
    ensure_can_delete,
    ensure_can_edit,
    ticket_permissions,
)
from app.domain.tickets import TicketAccess, TicketEdits, ticket_access

REPORTER_ID = uuid4()
ASSIGNEE_ID = uuid4()
LEAD_ID = uuid4()
MEMBER_ID = uuid4()
OTHER_LEAD_ID = uuid4()
TECH_LEAD_ID = uuid4()

VIEWERS: dict[str, tuple[UUID, bool, UserStatus]] = {
    "reporter": (REPORTER_ID, False, UserStatus.ACTIVE),
    "assignee": (ASSIGNEE_ID, False, UserStatus.ACTIVE),
    "member": (MEMBER_ID, False, UserStatus.ACTIVE),
    "project_lead": (LEAD_ID, False, UserStatus.ACTIVE),
    "other_project_lead": (OTHER_LEAD_ID, False, UserStatus.ACTIVE),
    "tech_lead": (TECH_LEAD_ID, True, UserStatus.ACTIVE),
    "deactivated_assignee": (ASSIGNEE_ID, False, UserStatus.DEACTIVATED),
    "deactivated_tech_lead": (TECH_LEAD_ID, True, UserStatus.DEACTIVATED),
}

# viewer -> (edit, change priority, assign, comment, delete) on an active project.
EXPECTED = {
    "reporter": (True, False, False, True, False),
    "assignee": (True, True, False, True, False),
    "member": (False, False, False, True, False),
    "project_lead": (True, True, True, True, False),
    "other_project_lead": (False, False, False, True, False),
    "tech_lead": (True, True, True, True, True),
    "deactivated_assignee": (False, False, False, False, False),
    "deactivated_tech_lead": (False, False, False, False, False),
}
CHECKS = (can_edit, can_change_priority, can_assign, can_comment, can_delete)


def access_for(viewer: str, *, archived: bool = False) -> TicketAccess:
    actor_id, is_tech_lead, status = VIEWERS[viewer]
    return ticket_access(
        actor_id=actor_id,
        actor_is_tech_lead=is_tech_lead,
        actor_status=status,
        reporter_id=REPORTER_ID,
        assignee_id=ASSIGNEE_ID,
        project_lead_id=LEAD_ID,
        project_archived=archived,
    )


@pytest.mark.parametrize("viewer", list(VIEWERS))
def test_permissions_on_an_active_project(viewer: str) -> None:
    access = access_for(viewer)

    assert tuple(check(access) for check in CHECKS) == EXPECTED[viewer]


@pytest.mark.parametrize("viewer", list(VIEWERS))
def test_archived_projects_allow_nothing_but_viewing(viewer: str) -> None:
    access = access_for(viewer, archived=True)

    assert tuple(check(access) for check in CHECKS) == (False,) * len(CHECKS)
    assert ticket_permissions(access, TicketStatus.OPEN).transitions == ()


def test_ticket_permissions_bundle_the_checks_and_transitions() -> None:
    assert ticket_permissions(access_for("assignee"), TicketStatus.OPEN) == TicketPermissions(
        can_edit=True,
        can_change_priority=True,
        can_assign=False,
        can_comment=True,
        can_attach=True,
        can_delete=False,
        transitions=(TicketAction.START_PROGRESS, TicketAction.RESOLVE),
    )


@pytest.mark.parametrize("viewer", ["reporter", "assignee", "project_lead", "tech_lead"])
def test_editors_may_edit_title_description_and_type(viewer: str) -> None:
    ensure_can_edit(access_for(viewer), TicketEdits(title="New", description="", type=None))


@pytest.mark.parametrize("viewer", ["member", "other_project_lead", "deactivated_assignee"])
def test_other_viewers_may_not_edit(viewer: str) -> None:
    with pytest.raises(ForbiddenError) as exc_info:
        ensure_can_edit(access_for(viewer), TicketEdits(title="New"))

    assert exc_info.value.detail == (
        "Only the reporter, the assignee, the project lead, or the tech lead can edit this ticket."
    )


def test_reporter_may_not_change_the_priority() -> None:
    with pytest.raises(ForbiddenError) as exc_info:
        ensure_can_edit(
            access_for("reporter"), TicketEdits(title="New", priority=TicketPriority.URGENT)
        )

    assert exc_info.value.detail == (
        "Only the assignee, the project lead, or the tech lead can change the priority."
    )


@pytest.mark.parametrize("viewer", ["assignee", "project_lead", "tech_lead"])
def test_workers_may_change_the_priority(viewer: str) -> None:
    ensure_can_edit(access_for(viewer), TicketEdits(priority=TicketPriority.URGENT))


def test_editing_an_archived_ticket_reports_forbidden_first_then_archived() -> None:
    with pytest.raises(ForbiddenError):
        ensure_can_edit(access_for("member", archived=True), TicketEdits(title="New"))
    with pytest.raises(ProjectArchivedError):
        ensure_can_edit(access_for("tech_lead", archived=True), TicketEdits(title="New"))


def test_anyone_active_may_comment_on_an_active_project() -> None:
    ensure_can_comment(access_for("member"))


def test_comments_on_archived_projects_are_rejected() -> None:
    with pytest.raises(ProjectArchivedError):
        ensure_can_comment(access_for("member", archived=True))


def test_deactivated_users_may_not_comment() -> None:
    with pytest.raises(ForbiddenError):
        ensure_can_comment(access_for("deactivated_assignee"))


def test_only_the_tech_lead_may_delete() -> None:
    ensure_can_delete(access_for("tech_lead"))

    with pytest.raises(ForbiddenError) as exc_info:
        ensure_can_delete(access_for("project_lead"))

    assert exc_info.value.detail == "Only the tech lead can delete tickets."


def test_deleting_in_an_archived_project_is_rejected() -> None:
    with pytest.raises(ProjectArchivedError):
        ensure_can_delete(access_for("tech_lead", archived=True))
