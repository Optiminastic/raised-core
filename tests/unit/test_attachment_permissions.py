"""Who may attach files and who may delete an attachment."""

from uuid import UUID, uuid4

import pytest

from app.core.errors import ForbiddenError, ProjectArchivedError
from app.domain.attachment_permissions import (
    AttachmentPermissions,
    attachment_permissions,
    ensure_can_attach,
    ensure_can_delete_attachment,
)
from app.domain.enums import TicketStatus, UserStatus
from app.domain.permissions import can_attach, can_comment, ticket_permissions
from app.domain.tickets import TicketAccess, ticket_access

UPLOADER_ID = uuid4()
REPORTER_ID = uuid4()
ASSIGNEE_ID = uuid4()
LEAD_ID = uuid4()
STAFF_ID = uuid4()
TECH_LEAD_ID = uuid4()

VIEWERS: dict[str, tuple[UUID, bool, UserStatus]] = {
    "uploader": (UPLOADER_ID, False, UserStatus.ACTIVE),
    "reporter": (REPORTER_ID, False, UserStatus.ACTIVE),
    "assignee": (ASSIGNEE_ID, False, UserStatus.ACTIVE),
    "project_lead": (LEAD_ID, False, UserStatus.ACTIVE),
    "other_staff": (STAFF_ID, False, UserStatus.ACTIVE),
    "tech_lead": (TECH_LEAD_ID, True, UserStatus.ACTIVE),
    "deactivated_uploader": (UPLOADER_ID, False, UserStatus.DEACTIVATED),
    "deactivated_project_lead": (LEAD_ID, False, UserStatus.DEACTIVATED),
}

CAN_DELETE = {
    "uploader": True,
    "reporter": False,
    "assignee": False,
    "project_lead": True,
    "other_staff": False,
    "tech_lead": True,
    "deactivated_uploader": False,
    "deactivated_project_lead": False,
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


def is_uploader(viewer: str) -> bool:
    return VIEWERS[viewer][0] == UPLOADER_ID


@pytest.mark.parametrize("archived", [False, True])
@pytest.mark.parametrize("viewer", list(VIEWERS))
def test_attaching_follows_the_comment_rule(viewer: str, archived: bool) -> None:
    access = access_for(viewer, archived=archived)

    assert can_attach(access) is can_comment(access)
    assert ticket_permissions(access, TicketStatus.OPEN).can_attach is can_comment(access)


@pytest.mark.parametrize("viewer", list(VIEWERS))
def test_delete_permission_on_an_active_project(viewer: str) -> None:
    permissions = attachment_permissions(access_for(viewer), is_uploader=is_uploader(viewer))

    assert permissions == AttachmentPermissions(can_delete=CAN_DELETE[viewer])


@pytest.mark.parametrize("viewer", list(VIEWERS))
def test_nothing_can_be_deleted_on_an_archived_project(viewer: str) -> None:
    access = access_for(viewer, archived=True)

    assert attachment_permissions(access, is_uploader=is_uploader(viewer)).can_delete is False


def test_active_staff_may_attach() -> None:
    ensure_can_attach(access_for("other_staff"))


def test_deactivated_users_may_not_attach() -> None:
    with pytest.raises(ForbiddenError) as exc_info:
        ensure_can_attach(access_for("deactivated_uploader"))

    assert exc_info.value.detail == "Only active users can add attachments."


def test_attaching_on_an_archived_project_is_rejected() -> None:
    with pytest.raises(ProjectArchivedError):
        ensure_can_attach(access_for("other_staff", archived=True))


@pytest.mark.parametrize("viewer", [name for name, allowed in CAN_DELETE.items() if allowed])
def test_uploader_and_leads_may_delete(viewer: str) -> None:
    ensure_can_delete_attachment(access_for(viewer), is_uploader=is_uploader(viewer))


@pytest.mark.parametrize("viewer", [name for name, allowed in CAN_DELETE.items() if not allowed])
def test_others_may_not_delete(viewer: str) -> None:
    with pytest.raises(ForbiddenError) as exc_info:
        ensure_can_delete_attachment(access_for(viewer), is_uploader=is_uploader(viewer))

    assert exc_info.value.detail == (
        "Only the uploader, the project lead, or the tech lead can delete this attachment."
    )


def test_deleting_on_an_archived_project_reports_forbidden_first_then_archived() -> None:
    with pytest.raises(ForbiddenError):
        ensure_can_delete_attachment(access_for("reporter", archived=True), is_uploader=False)
    with pytest.raises(ProjectArchivedError):
        ensure_can_delete_attachment(access_for("uploader", archived=True), is_uploader=True)
