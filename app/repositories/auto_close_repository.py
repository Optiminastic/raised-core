from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Text, Uuid, column, select, update, values
from sqlalchemy.orm import Session

from app.domain.enums import TicketResolution, TicketStatus
from app.domain.workflow import WorkflowState
from app.models import Project, Ticket

CLOSING_VALUES_NAME = "closing"


@dataclass(frozen=True)
class DueTicket:
    """A resolved ticket waiting for auto-close, with what the workflow and notifications need."""

    id: UUID
    state: WorkflowState
    reporter_id: UUID
    assignee_id: UUID


class AutoCloseRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def lock_due(self, *, resolved_before: datetime, limit: int) -> list[DueTicket]:
        """Resolved tickets of active projects, resolved before the cutoff, oldest first.

        Rows are locked until the transaction ends; rows another run holds are skipped
        (`SKIP LOCKED`), so overlapping runs neither wait nor close a ticket twice.
        Soft-deleted tickets and archived (read-only) projects are left alone.
        """
        rows = self._session.execute(
            select(
                Ticket.id,
                Ticket.status,
                Ticket.resolution,
                Ticket.resolved_at,
                Ticket.closed_at,
                Ticket.reporter_id,
                Ticket.assignee_id,
            )
            .join(Project, Project.id == Ticket.project_id)
            .where(
                Ticket.status == TicketStatus.RESOLVED,
                Ticket.resolved_at < resolved_before,
                Ticket.deleted_at.is_(None),
                Project.archived_at.is_(None),
            )
            .order_by(Ticket.resolved_at, Ticket.id)
            .limit(limit)
            .with_for_update(of=Ticket, skip_locked=True)
        ).all()
        return [
            DueTicket(
                id=row.id,
                state=WorkflowState(row.status, row.resolution, row.resolved_at, row.closed_at),
                reporter_id=row.reporter_id,
                assignee_id=row.assignee_id,
            )
            for row in rows
        ]

    def write_closed_states(self, states: Sequence[tuple[UUID, WorkflowState]]) -> set[UUID]:
        """Writes each ticket's new workflow state in one statement and bumps its version.

        The update re-checks that the ticket is still resolved; the returned ids are the tickets
        actually changed.
        """
        if not states:
            return set()
        closing = values(
            column("id", Uuid()),
            column("status", Text()),
            column("resolution", Text()),
            column("resolved_at", DateTime(timezone=True)),
            column("closed_at", DateTime(timezone=True)),
            name=CLOSING_VALUES_NAME,
        ).data(
            [
                (
                    ticket_id,
                    state.status.value,
                    _resolution_value(state.resolution),
                    state.resolved_at,
                    state.closed_at,
                )
                for ticket_id, state in states
            ]
        )
        rows = self._session.execute(
            update(Ticket)
            .where(Ticket.id == closing.c.id, Ticket.status == TicketStatus.RESOLVED)
            .values(
                status=closing.c.status,
                resolution=closing.c.resolution,
                resolved_at=closing.c.resolved_at,
                closed_at=closing.c.closed_at,
                version=Ticket.version + 1,
            )
            .returning(Ticket.id)
            .execution_options(synchronize_session="fetch")
        ).all()
        return {row[0] for row in rows}


def _resolution_value(resolution: TicketResolution | None) -> str | None:
    return None if resolution is None else resolution.value
