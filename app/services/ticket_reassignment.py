from uuid import UUID

from sqlalchemy.orm import Session

from app.domain.assignment import ReassignmentReason, reassigned_statuses
from app.domain.enums import HistoryField
from app.domain.notification_rules import NotificationEvent, TicketPeople
from app.models import TicketHistory
from app.repositories.ticket_history_repository import TicketHistoryRepository
from app.repositories.ticket_repository import TicketRepository
from app.repositories.ticket_watcher_repository import TicketWatcherRepository
from app.services.notification_service import NotificationService


class TicketReassignments:
    """Automatic reassignments inside the caller's transaction.

    Each moved ticket gets a history entry with no actor (system) and a new version, the
    new assignee starts watching it, and the new assignee gets an `assigned` notification with
    no actor and no email, unless they made the change. `actor_id` is the person whose change
    moved the tickets. The work is a fixed number of statements, however many tickets move.
    """

    def __init__(self, session: Session) -> None:
        self._tickets = TicketRepository(session)
        self._history = TicketHistoryRepository(session)
        self._watchers = TicketWatcherRepository(session)
        self._notifications = NotificationService(session)

    def after_lead_change(
        self, *, project_id: UUID, old_lead_id: UUID, new_lead_id: UUID, actor_id: UUID
    ) -> None:
        self._move(
            ReassignmentReason.LEAD_CHANGED,
            actor_id=actor_id,
            from_assignee_id=old_lead_id,
            project_id=project_id,
            to_assignee_id=new_lead_id,
        )

    def after_member_removed(
        self, *, project_id: UUID, user_id: UUID, lead_id: UUID, actor_id: UUID
    ) -> None:
        self._move(
            ReassignmentReason.MEMBER_REMOVED,
            actor_id=actor_id,
            from_assignee_id=user_id,
            project_id=project_id,
            to_assignee_id=lead_id,
        )

    def after_user_deactivated(self, *, user_id: UUID, actor_id: UUID) -> None:
        """Tickets in every project return to that project's lead."""
        self._move(ReassignmentReason.USER_DEACTIVATED, actor_id=actor_id, from_assignee_id=user_id)

    def _move(
        self,
        reason: ReassignmentReason,
        *,
        actor_id: UUID,
        from_assignee_id: UUID,
        project_id: UUID | None = None,
        to_assignee_id: UUID | None = None,
    ) -> None:
        moved = self._tickets.reassign(
            from_assignee_id=from_assignee_id,
            statuses=reassigned_statuses(reason),
            project_id=project_id,
            to_assignee_id=to_assignee_id,
        )
        self._history.add(
            TicketHistory(
                ticket_id=item.ticket_id,
                actor_id=None,
                field=HistoryField.ASSIGNEE,
                old_value=str(from_assignee_id),
                new_value=str(item.new_assignee_id),
            )
            for item in moved
        )
        self._watchers.add((item.ticket_id, item.new_assignee_id) for item in moved)
        self._notifications.notify_many(
            NotificationEvent.AUTO_REASSIGNED,
            {item.ticket_id: TicketPeople(assignee_id=item.new_assignee_id) for item in moved},
            actor_id=actor_id,
        )
