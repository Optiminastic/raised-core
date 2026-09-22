from datetime import datetime

from sqlalchemy.orm import Session

from app.core.clock import Clock, utc_now
from app.core.constants import AUTO_CLOSE_AFTER, AUTO_CLOSE_BATCH_SIZE
from app.domain.enums import TicketAction
from app.domain.notification_rules import NotificationEvent, TicketPeople
from app.domain.tickets import FieldChange, TicketAccess, TicketRole
from app.domain.workflow import (
    WorkflowState,
    apply_transition,
    require_transition,
    workflow_changes,
)
from app.models import TicketHistory
from app.repositories.auto_close_repository import AutoCloseRepository, DueTicket
from app.repositories.ticket_history_repository import TicketHistoryRepository
from app.services.notification_service import NotificationService

# The auto-close job acts as the system; it runs only on active projects (see lock_due).
SYSTEM_ACCESS = TicketAccess(
    roles=frozenset({TicketRole.SYSTEM}), actor_active=True, project_archived=False
)


class AutoCloseService:
    """Closes resolved tickets that nobody confirmed or reopened in time (spec "Auto-close Job").

    Each batch is one transaction: the tickets close with their resolution kept, a history
    entry with a null actor, and `auto_closed` notifications for the reporter and assignee.
    """

    def __init__(self, session: Session, *, clock: Clock = utc_now) -> None:
        self._session = session
        self._tickets = AutoCloseRepository(session)
        self._history = TicketHistoryRepository(session)
        self._notifications = NotificationService(session, clock=clock)
        self._clock = clock

    def close_due_tickets(self, *, batch_size: int = AUTO_CLOSE_BATCH_SIZE) -> int:
        """Returns how many tickets this run closed."""
        now = self._clock()
        resolved_before = now - AUTO_CLOSE_AFTER
        closed_total = 0
        while True:
            due = self._tickets.lock_due(resolved_before=resolved_before, limit=batch_size)
            closed = self._close_batch(due, now) if due else 0
            self._session.commit()
            closed_total += closed
            # A short batch was the last one; closing nothing means another run owns the rest.
            if len(due) < batch_size or closed == 0:
                return closed_total

    def _close_batch(self, due: list[DueTicket], now: datetime) -> int:
        new_states = {ticket.id: _closed_state(ticket.state, now) for ticket in due}
        closed_ids = self._tickets.write_closed_states(list(new_states.items()))
        closed = [ticket for ticket in due if ticket.id in closed_ids]
        self._history.add(
            _history_entry(ticket, change)
            for ticket in closed
            for change in workflow_changes(ticket.state, new_states[ticket.id])
        )
        self._notifications.notify_many(
            NotificationEvent.AUTO_CLOSED,
            {
                ticket.id: TicketPeople(
                    assignee_id=ticket.assignee_id, reporter_id=ticket.reporter_id
                )
                for ticket in closed
            },
        )
        return len(closed)


def _closed_state(current: WorkflowState, now: datetime) -> WorkflowState:
    rule = require_transition(SYSTEM_ACCESS, TicketAction.CLOSE, current.status)
    return apply_transition(rule, current, resolution=None, comment=None, now=now).state


def _history_entry(ticket: DueTicket, change: FieldChange) -> TicketHistory:
    return TicketHistory(
        ticket_id=ticket.id,
        actor_id=None,
        field=change.field,
        old_value=change.old_value,
        new_value=change.new_value,
    )
