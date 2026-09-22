"""Comment permissions: the author edits; the author and the tech lead delete (Jira defaults)."""

from dataclasses import dataclass

from app.core.errors import ForbiddenError
from app.domain.tickets import TicketAccess, TicketRole, ensure_project_not_archived

EDIT_COMMENT_FORBIDDEN_DETAIL = "Only the author can edit this comment."
DELETE_COMMENT_FORBIDDEN_DETAIL = "Only the author or the tech lead can delete this comment."


@dataclass(frozen=True)
class CommentPermissions:
    can_edit: bool
    can_delete: bool


def _may_edit(access: TicketAccess, *, is_author: bool) -> bool:
    return access.actor_active and is_author


def _may_delete(access: TicketAccess, *, is_author: bool) -> bool:
    return access.actor_active and (is_author or TicketRole.TECH_LEAD in access.roles)


def comment_permissions(access: TicketAccess, *, is_author: bool) -> CommentPermissions:
    """Both are false on an archived project."""
    writable = not access.project_archived
    return CommentPermissions(
        can_edit=writable and _may_edit(access, is_author=is_author),
        can_delete=writable and _may_delete(access, is_author=is_author),
    )


def ensure_can_edit_comment(access: TicketAccess, *, is_author: bool) -> None:
    """Missing permission is reported before an archived project, as for tickets."""
    if not _may_edit(access, is_author=is_author):
        raise ForbiddenError(EDIT_COMMENT_FORBIDDEN_DETAIL)
    ensure_project_not_archived(access)


def ensure_can_delete_comment(access: TicketAccess, *, is_author: bool) -> None:
    if not _may_delete(access, is_author=is_author):
        raise ForbiddenError(DELETE_COMMENT_FORBIDDEN_DETAIL)
    ensure_project_not_archived(access)
