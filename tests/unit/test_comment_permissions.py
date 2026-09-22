"""Who may edit or delete a comment: the author edits; the author and the tech lead delete."""

from uuid import UUID, uuid4

import pytest

from app.core.errors import ForbiddenError, ProjectArchivedError
from app.domain.comment_permissions import (
    CommentPermissions,
    comment_permissions,
    ensure_can_delete_comment,
    ensure_can_edit_comment,
)
from app.domain.enums import UserStatus
from app.domain.tickets import TicketAccess, ticket_access

AUTHOR_ID = uuid4()
REPORTER_ID = uuid4()
ASSIGNEE_ID = uuid4()
LEAD_ID = uuid4()
STAFF_ID = uuid4()
TECH_LEAD_ID = uuid4()

# viewer -> (actor id, is tech lead, status)
VIEWERS: dict[str, tuple[UUID, bool, UserStatus]] = {
    "author": (AUTHOR_ID, False, UserStatus.ACTIVE),
    "reporter": (REPORTER_ID, False, UserStatus.ACTIVE),
    "assignee": (ASSIGNEE_ID, False, UserStatus.ACTIVE),
    "project_lead": (LEAD_ID, False, UserStatus.ACTIVE),
    "other_staff": (STAFF_ID, False, UserStatus.ACTIVE),
    "tech_lead": (TECH_LEAD_ID, True, UserStatus.ACTIVE),
    "deactivated_author": (AUTHOR_ID, False, UserStatus.DEACTIVATED),
    "deactivated_tech_lead": (TECH_LEAD_ID, True, UserStatus.DEACTIVATED),
}

# viewer -> (can edit, can delete) on an active project
EXPECTED = {
    "author": (True, True),
    "reporter": (False, False),
    "assignee": (False, False),
    "project_lead": (False, False),
    "other_staff": (False, False),
    "tech_lead": (False, True),
    "deactivated_author": (False, False),
    "deactivated_tech_lead": (False, False),
}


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


def is_author(viewer: str) -> bool:
    return VIEWERS[viewer][0] == AUTHOR_ID


@pytest.mark.parametrize("viewer", list(VIEWERS))
def test_permissions_on_an_active_project(viewer: str) -> None:
    permissions = comment_permissions(access_for(viewer), is_author=is_author(viewer))

    assert (permissions.can_edit, permissions.can_delete) == EXPECTED[viewer]


@pytest.mark.parametrize("viewer", list(VIEWERS))
def test_archived_projects_allow_neither(viewer: str) -> None:
    permissions = comment_permissions(
        access_for(viewer, archived=True), is_author=is_author(viewer)
    )

    assert permissions == CommentPermissions(can_edit=False, can_delete=False)


def test_a_tech_lead_who_wrote_the_comment_may_edit_it() -> None:
    permissions = comment_permissions(access_for("tech_lead"), is_author=True)

    assert permissions == CommentPermissions(can_edit=True, can_delete=True)


@pytest.mark.parametrize("viewer", [name for name, (edit, _) in EXPECTED.items() if not edit])
def test_non_authors_may_not_edit(viewer: str) -> None:
    with pytest.raises(ForbiddenError) as exc_info:
        ensure_can_edit_comment(access_for(viewer), is_author=is_author(viewer))

    assert exc_info.value.detail == "Only the author can edit this comment."


@pytest.mark.parametrize("viewer", [name for name, (_, delete) in EXPECTED.items() if not delete])
def test_others_may_not_delete(viewer: str) -> None:
    with pytest.raises(ForbiddenError) as exc_info:
        ensure_can_delete_comment(access_for(viewer), is_author=is_author(viewer))

    assert exc_info.value.detail == "Only the author or the tech lead can delete this comment."


def test_allowed_actions_pass() -> None:
    ensure_can_edit_comment(access_for("author"), is_author=True)
    ensure_can_delete_comment(access_for("author"), is_author=True)
    ensure_can_delete_comment(access_for("tech_lead"), is_author=False)


def test_archived_projects_report_forbidden_first_then_archived() -> None:
    with pytest.raises(ForbiddenError):
        ensure_can_edit_comment(access_for("tech_lead", archived=True), is_author=False)
    with pytest.raises(ProjectArchivedError):
        ensure_can_edit_comment(access_for("author", archived=True), is_author=True)
    with pytest.raises(ForbiddenError):
        ensure_can_delete_comment(access_for("project_lead", archived=True), is_author=False)
    with pytest.raises(ProjectArchivedError):
        ensure_can_delete_comment(access_for("tech_lead", archived=True), is_author=False)
