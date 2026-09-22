"""Attachment permissions: active staff attach; the uploader and the leads delete."""

from dataclasses import dataclass

from app.core.errors import ForbiddenError
from app.domain.tickets import (
    TicketAccess,
    TicketRole,
    ensure_project_not_archived,
    holds_any_role,
)

LEAD_ROLES = frozenset({TicketRole.PROJECT_LEAD, TicketRole.TECH_LEAD})

ATTACH_FORBIDDEN_DETAIL = "Only active users can add attachments."
DELETE_ATTACHMENT_FORBIDDEN_DETAIL = (
    "Only the uploader, the project lead, or the tech lead can delete this attachment."
)


@dataclass(frozen=True)
class AttachmentPermissions:
    can_delete: bool


def _may_delete(access: TicketAccess, *, is_uploader: bool) -> bool:
    return access.actor_active and (is_uploader or holds_any_role(access, LEAD_ROLES))


def attachment_permissions(access: TicketAccess, *, is_uploader: bool) -> AttachmentPermissions:
    """Nothing can be deleted on an archived project."""
    return AttachmentPermissions(
        can_delete=not access.project_archived and _may_delete(access, is_uploader=is_uploader)
    )


def ensure_can_attach(access: TicketAccess) -> None:
    """The raising form of `permissions.can_attach` (the comment rule)."""
    if not access.actor_active:
        raise ForbiddenError(ATTACH_FORBIDDEN_DETAIL)
    ensure_project_not_archived(access)


def ensure_can_delete_attachment(access: TicketAccess, *, is_uploader: bool) -> None:
    """Missing permission is reported before an archived project, as for tickets."""
    if not _may_delete(access, is_uploader=is_uploader):
        raise ForbiddenError(DELETE_ATTACHMENT_FORBIDDEN_DETAIL)
    ensure_project_not_archived(access)
