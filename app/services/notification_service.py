from collections.abc import Iterable, Mapping, Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.clock import Clock, utc_now
from app.core.errors import NotFoundError
from app.domain.enums import UserStatus
from app.domain.notification_rules import (
    NotificationEvent,
    PlannedNotification,
    TicketPeople,
    notifiable_only,
    notifies_watchers,
    plan_notifications,
    recorded_actor_id,
    sends_email,
)
from app.models import Notification, Ticket, User
from app.repositories.notification_repository import NotificationEntry, NotificationRepository
from app.repositories.user_repository import UserRepository
from app.services.notification_emails import NotificationEmails

NOTIFICATION_NOT_FOUND_DETAIL = "Notification not found."


class NotificationService:
    """Reads and marks the current user's notifications, and writes new ones.

    `notify` and `notify_many` work inside the caller's transaction and never commit, so a
    notification exists exactly when the change it describes does. `emails` is None when SMTP
    is not configured; then no email is prepared.
    """

    def __init__(
        self,
        session: Session,
        *,
        emails: NotificationEmails | None = None,
        clock: Clock = utc_now,
    ) -> None:
        self._session = session
        self._notifications = NotificationRepository(session)
        self._users = UserRepository(session)
        self._emails = emails
        self._clock = clock

    def list_notifications(
        self, *, actor: User, unread_only: bool, page: int, page_size: int
    ) -> tuple[list[NotificationEntry], int]:
        return self._notifications.list_for_recipient(
            actor.id, unread_only=unread_only, offset=(page - 1) * page_size, limit=page_size
        )

    def count_unread(self, *, actor: User) -> int:
        return self._notifications.count_unread(actor.id)

    def mark_read(self, *, actor: User, notification_id: UUID) -> None:
        """Idempotent. Another user's notification reads as not found."""
        if not self._notifications.mark_read(notification_id, actor.id, read_at=self._clock()):
            raise NotFoundError(NOTIFICATION_NOT_FOUND_DETAIL)
        self._session.commit()

    def mark_all_read(self, *, actor: User) -> None:
        self._notifications.mark_all_read(actor.id, read_at=self._clock())
        self._session.commit()

    def notify(
        self,
        event: NotificationEvent,
        *,
        ticket: Ticket,
        actor: User,
        mentioned_ids: Iterable[UUID] = (),
    ) -> None:
        """Notifications for one person's action on one ticket, with emails where the rules say.

        Call after the change is applied to `ticket`; unknown and deactivated users are skipped.
        """
        # An assignment made in this transaction reaches assignee_id only when it is flushed.
        self._session.flush()
        watcher_ids = self._notifications.watcher_ids(ticket.id) if notifies_watchers(event) else ()
        people = TicketPeople(
            assignee_id=ticket.assignee_id,
            reporter_id=ticket.reporter_id,
            watcher_ids=watcher_ids,
        )
        planned = plan_notifications(
            event, actor_id=actor.id, people=people, mentioned_ids=mentioned_ids
        )
        recipients = self._users.get_many({item.recipient_id for item in planned})
        kept = notifiable_only(planned, _statuses(recipients))
        shown_actor_id = recorded_actor_id(event, actor.id)
        notifications = [_notification(ticket.id, shown_actor_id, item) for item in kept]
        self._notifications.add(notifications)
        actor_name = None if shown_actor_id is None else actor.display_name
        self._queue_emails(ticket, actor_name, kept, notifications, recipients)

    def notify_many(
        self,
        event: NotificationEvent,
        people_by_ticket: Mapping[UUID, TicketPeople],
        *,
        actor_id: UUID | None = None,
    ) -> None:
        """Automatic events (reassignment, auto-close) for many tickets at once; never emails.

        `actor_id` is the person whose change caused the event, or None for the auto-close job.
        A fixed number of statements, however many tickets there are.
        """
        if sends_email(event):
            raise ValueError(f"{event} sends email, so notify each ticket with notify()")
        plans = {
            ticket_id: plan_notifications(event, actor_id=actor_id, people=people)
            for ticket_id, people in people_by_ticket.items()
        }
        recipient_ids = {item.recipient_id for planned in plans.values() for item in planned}
        statuses = _statuses(self._users.get_many(recipient_ids))
        shown_actor_id = recorded_actor_id(event, actor_id)
        self._notifications.add(
            [
                _notification(ticket_id, shown_actor_id, item)
                for ticket_id, planned in plans.items()
                for item in notifiable_only(planned, statuses)
            ]
        )

    def _queue_emails(
        self,
        ticket: Ticket,
        actor_name: str | None,
        planned: Sequence[PlannedNotification],
        notifications: Sequence[Notification],
        recipients: Mapping[UUID, User],
    ) -> None:
        if self._emails is None:
            return
        for item, notification in zip(planned, notifications, strict=True):
            if not item.send_email:
                continue
            self._emails.queue(
                notification,
                to=recipients[item.recipient_id].email,
                ticket_key=ticket.key,
                ticket_title=ticket.title,
                actor_name=actor_name,
            )


def _statuses(users: Mapping[UUID, User]) -> dict[UUID, UserStatus]:
    return {user_id: user.status for user_id, user in users.items()}


def _notification(
    ticket_id: UUID, actor_id: UUID | None, planned: PlannedNotification
) -> Notification:
    return Notification(
        recipient_id=planned.recipient_id,
        ticket_id=ticket_id,
        actor_id=actor_id,
        kind=planned.kind,
    )
