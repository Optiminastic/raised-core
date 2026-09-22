"""Comments: list, add, edit, and soft delete, with mentions resolved for notifications.

Hooks for notifications:
- `write_comment` runs for every new comment (the comments API and transition comments) inside
  the caller's transaction and returns the mentioned users.
- `edit_comment` returns only the users mentioned for the first time by the edit.
Mentioned users are resolved to active or invited users; the author is not removed.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.clock import Clock, utc_now
from app.core.errors import NotFoundError
from app.domain.comment_permissions import (
    CommentPermissions,
    comment_permissions,
    ensure_can_delete_comment,
    ensure_can_edit_comment,
)
from app.domain.mentions import added_mention_ids, extract_mention_ids, resolve_mentions
from app.domain.notification_rules import NotificationEvent
from app.domain.permissions import ensure_can_comment
from app.domain.tickets import TicketAccess
from app.models import Ticket, TicketComment, User
from app.repositories.comment_repository import CommentRepository
from app.repositories.ticket_repository import TicketRepository
from app.repositories.ticket_watcher_repository import TicketWatcherRepository
from app.repositories.user_repository import UserRepository
from app.services.notification_service import NotificationService
from app.services.ticket_lookup import access_to, require_ticket

COMMENT_NOT_FOUND_DETAIL = "Comment not found."
NO_MENTIONS: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class CommentDetails:
    """A comment and what the viewer may do with it."""

    comment: TicketComment
    permissions: CommentPermissions


@dataclass(frozen=True)
class WrittenComment:
    """A comment written in the caller's transaction and the users its mentions notify."""

    comment: TicketComment
    mentioned_user_ids: tuple[UUID, ...]


@dataclass(frozen=True)
class SavedComment:
    """An added or edited comment as its author sees it, and the users to notify of mentions.

    For an edit, only mentions added by that edit are listed.
    """

    details: CommentDetails
    ticket: Ticket
    mentioned_user_ids: tuple[UUID, ...]


class CommentService:
    def __init__(
        self,
        session: Session,
        clock: Clock = utc_now,
        *,
        notifications: NotificationService | None = None,
    ) -> None:
        """`notifications` defaults to in-app notifications without email."""
        self._session = session
        if notifications is None:
            notifications = NotificationService(session, clock=clock)
        self._notifications = notifications
        self._tickets = TicketRepository(session)
        self._comments = CommentRepository(session)
        self._watchers = TicketWatcherRepository(session)
        self._users = UserRepository(session)
        self._clock = clock

    def list_comments(
        self, *, actor: User, key: str, page: int, page_size: int
    ) -> tuple[list[CommentDetails], int]:
        """Oldest first, with the viewer's permissions on each comment."""
        ticket = require_ticket(self._tickets, key)
        access = access_to(ticket, actor)
        comments, total = self._comments.list_for_ticket(
            ticket.id, offset=(page - 1) * page_size, limit=page_size
        )
        return [_details(comment, access, actor) for comment in comments], total

    def add_comment(self, *, actor: User, key: str, body: str) -> SavedComment:
        ticket = require_ticket(self._tickets, key)
        access = access_to(ticket, actor)
        ensure_can_comment(access)
        written = self.write_comment(ticket, author=actor, body=body)
        self._notifications.notify(
            NotificationEvent.COMMENTED,
            ticket=ticket,
            actor=actor,
            mentioned_ids=written.mentioned_user_ids,
        )
        self._session.commit()
        return SavedComment(
            details=_details(written.comment, access, actor),
            ticket=ticket,
            mentioned_user_ids=written.mentioned_user_ids,
        )

    def write_comment(self, ticket: Ticket, *, author: User, body: str) -> WrittenComment:
        """Add a comment inside the caller's transaction; commenters watch the ticket (Jira)."""
        comment = TicketComment(ticket_id=ticket.id, author=author, body=body)
        self._comments.add(comment)
        self._watchers.add([(ticket.id, author.id)])
        self._tickets.touch(ticket.id)
        return WrittenComment(
            comment=comment, mentioned_user_ids=self._mentionable(extract_mention_ids(body))
        )

    def edit_comment(self, *, actor: User, comment_id: UUID, body: str) -> SavedComment:
        """The author edits; an unchanged body touches neither the comment nor the ticket."""
        comment = self._require_comment(comment_id, for_update=True)
        ticket = comment.ticket
        access = access_to(ticket, actor)
        ensure_can_edit_comment(access, is_author=comment.author_id == actor.id)

        mentioned = NO_MENTIONS
        if body != comment.body:
            mentioned = self._mentionable(added_mention_ids(comment.body, body))
            comment.body = body
            comment.edited_at = self._clock()
            self._tickets.touch(ticket.id)
            self._notifications.notify(
                NotificationEvent.COMMENT_EDITED,
                ticket=ticket,
                actor=actor,
                mentioned_ids=mentioned,
            )
        self._session.commit()
        return SavedComment(
            details=_details(comment, access, actor), ticket=ticket, mentioned_user_ids=mentioned
        )

    def delete_comment(self, *, actor: User, comment_id: UUID) -> None:
        """Soft delete by the author or the tech lead; attachments stay on the ticket."""
        comment = self._require_comment(comment_id, for_update=True)
        ticket = comment.ticket
        ensure_can_delete_comment(access_to(ticket, actor), is_author=comment.author_id == actor.id)
        comment.deleted_at = self._clock()
        self._tickets.touch(ticket.id)
        self._session.commit()

    def _require_comment(self, comment_id: UUID, *, for_update: bool) -> TicketComment:
        comment = self._comments.get(comment_id, for_update=for_update)
        if comment is None:
            raise NotFoundError(COMMENT_NOT_FOUND_DETAIL)
        return comment

    def _mentionable(self, mentioned_ids: Sequence[UUID]) -> tuple[UUID, ...]:
        users = self._users.get_many(set(mentioned_ids))
        statuses = {user_id: user.status for user_id, user in users.items()}
        return tuple(resolve_mentions(mentioned_ids, statuses))


def _details(comment: TicketComment, access: TicketAccess, actor: User) -> CommentDetails:
    return CommentDetails(
        comment=comment,
        permissions=comment_permissions(access, is_author=comment.author_id == actor.id),
    )
