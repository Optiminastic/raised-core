from collections.abc import Sequence
from dataclasses import dataclass, replace
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.clock import Clock, utc_now
from app.core.errors import FieldError, ProjectArchivedError, ValidationError
from app.domain.assignment import initial_watcher_ids, plan_assignment
from app.domain.enums import (
    HistoryField,
    SortOrder,
    TicketAction,
    TicketPriority,
    TicketResolution,
    TicketSort,
    TicketStatus,
    TicketType,
)
from app.domain.notification_rules import NotificationEvent, event_for_transition
from app.domain.permissions import (
    TicketPermissions,
    ensure_can_delete,
    ensure_can_edit,
    ticket_permissions,
)
from app.domain.projects import ensure_project_active, normalize_project_key
from app.domain.tickets import (
    FieldChange,
    TicketEdits,
    TicketFields,
    TicketListFilters,
    apply_edits,
    build_search,
    edit_changes,
    ensure_current_version,
    normalize_ticket_description,
    resolve_person_filter,
)
from app.domain.workflow import (
    WorkflowState,
    apply_transition,
    require_transition,
    workflow_changes,
)
from app.models import Ticket, TicketHistory, User
from app.repositories.project_repository import ProjectRepository
from app.repositories.ticket_history_repository import TicketHistoryRepository
from app.repositories.ticket_repository import TicketRepository
from app.repositories.ticket_watcher_repository import TicketWatcherRepository
from app.repositories.user_repository import UserRepository
from app.services.comment_service import CommentService
from app.services.notification_service import NotificationService
from app.services.project_service import PROJECT_NOT_FOUND_DETAIL
from app.services.ticket_lookup import access_to, require_ticket

PROJECT_KEY_FIELD = "project_key"
ASSIGNEE_FILTER_FIELD = "assignee"
REPORTER_FILTER_FIELD = "reporter"


@dataclass(frozen=True)
class TicketDetails:
    ticket: Ticket
    watcher_count: int
    is_watching: bool
    comment_count: int
    attachment_count: int
    permissions: TicketPermissions


@dataclass(frozen=True)
class HistoryEntryDetails:
    """A history entry with the people named by an assignee change."""

    history: TicketHistory
    old_user: User | None
    new_user: User | None


@dataclass(frozen=True)
class TicketListRequest:
    """List parameters as the API receives them; empty means any."""

    project_keys: Sequence[str] = ()
    statuses: Sequence[TicketStatus] = ()
    types: Sequence[TicketType] = ()
    priorities: Sequence[TicketPriority] = ()
    assignee: str | None = None
    reporter: str | None = None
    watching: bool = False
    query: str | None = None
    sort: TicketSort = TicketSort.UPDATED_AT
    order: SortOrder = SortOrder.DESC


class TicketService:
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
        self._history = TicketHistoryRepository(session)
        self._watchers = TicketWatcherRepository(session)
        self._projects = ProjectRepository(session)
        self._users = UserRepository(session)
        self._comments = CommentService(session, notifications=notifications)
        self._clock = clock

    def list_tickets(
        self, *, actor: User, request: TicketListRequest, page: int, page_size: int
    ) -> tuple[list[Ticket], int]:
        filters = TicketListFilters(
            project_keys=tuple(normalize_project_key(key) for key in request.project_keys),
            statuses=tuple(request.statuses),
            types=tuple(request.types),
            priorities=tuple(request.priorities),
            assignee_id=resolve_person_filter(
                request.assignee, viewer_id=actor.id, field=ASSIGNEE_FILTER_FIELD
            ),
            reporter_id=resolve_person_filter(
                request.reporter, viewer_id=actor.id, field=REPORTER_FILTER_FIELD
            ),
            watcher_id=actor.id if request.watching else None,
            search=build_search(request.query),
        )
        return self._tickets.search(
            filters,
            sort=request.sort,
            order=request.order,
            offset=(page - 1) * page_size,
            limit=page_size,
        )

    def get_ticket(self, *, actor: User, key: str) -> TicketDetails:
        return self._describe(require_ticket(self._tickets, key), actor)

    def create_ticket(
        self,
        *,
        actor: User,
        project_key: str,
        title: str,
        description: str,
        type: TicketType,
        priority: TicketPriority,
    ) -> TicketDetails:
        project = self._projects.get_by_key(normalize_project_key(project_key))
        if project is None:
            raise ValidationError([FieldError(PROJECT_KEY_FIELD, PROJECT_NOT_FOUND_DETAIL)])
        ensure_project_active(project.archived_at)
        allocated = self._projects.allocate_ticket_number(project.id)
        if allocated is None:
            raise ProjectArchivedError()

        ticket = Ticket(
            project=project,
            number=allocated.number,
            title=title,
            description=normalize_ticket_description(description),
            type=type,
            priority=priority,
            reporter=actor,
            # Read from the identity map: the lead is already loaded with the project.
            assignee=self._users.get_by_id(allocated.lead_id),
        )
        self._tickets.add(ticket)
        self._history.add(
            [
                TicketHistory(ticket_id=ticket.id, actor_id=actor.id, field=HistoryField.CREATED),
                TicketHistory(
                    ticket_id=ticket.id,
                    actor_id=None,
                    field=HistoryField.ASSIGNEE,
                    new_value=str(allocated.lead_id),
                ),
            ]
        )
        watcher_ids = initial_watcher_ids(reporter_id=actor.id, assignee_id=allocated.lead_id)
        self._watchers.add((ticket.id, user_id) for user_id in watcher_ids)
        self._notifications.notify(NotificationEvent.CREATED, ticket=ticket, actor=actor)
        self._session.commit()
        return self._describe(ticket, actor)

    def update_ticket(
        self, *, actor: User, key: str, edits: TicketEdits, version: int
    ) -> TicketDetails:
        ticket = require_ticket(self._tickets, key, for_update=True)
        ensure_can_edit(access_to(ticket, actor), edits)
        ensure_current_version(current=ticket.version, expected=version)

        before = TicketFields(ticket.title, ticket.description, ticket.type, ticket.priority)
        after = apply_edits(before, _normalized(edits))
        changes = edit_changes(before, after)
        if changes:
            ticket.title, ticket.description = after.title, after.description
            ticket.type, ticket.priority = after.type, after.priority
            self._record_change(ticket, actor, changes)
        self._session.commit()
        return self._describe(ticket, actor)

    def assign_ticket(
        self, *, actor: User, key: str, assignee_id: UUID, version: int
    ) -> TicketDetails:
        ticket = require_ticket(self._tickets, key, for_update=True)
        assignee = self._users.get_by_id(assignee_id)
        is_member = (
            assignee is not None
            and self._projects.get_member(ticket.project_id, assignee.id) is not None
        )
        joins_project = plan_assignment(
            access_to(ticket, actor),
            assignee_status=assignee.status if assignee else None,
            assignee_is_member=is_member,
        )
        ensure_current_version(current=ticket.version, expected=version)
        if assignee is None or assignee.id == ticket.assignee_id:
            return self._describe(ticket, actor)

        if joins_project:
            self._projects.add_member(ticket.project, assignee)
        change = FieldChange(HistoryField.ASSIGNEE, str(ticket.assignee_id), str(assignee.id))
        ticket.assignee = assignee
        self._record_change(ticket, actor, [change])
        self._watchers.add([(ticket.id, assignee.id)])
        self._notifications.notify(NotificationEvent.REASSIGNED, ticket=ticket, actor=actor)
        self._session.commit()
        return self._describe(ticket, actor)

    def transition_ticket(
        self,
        *,
        actor: User,
        key: str,
        action: TicketAction,
        resolution: TicketResolution | None,
        comment: str | None,
        version: int,
    ) -> TicketDetails:
        ticket = require_ticket(self._tickets, key, for_update=True)
        rule = require_transition(access_to(ticket, actor), action, ticket.status)
        ensure_current_version(current=ticket.version, expected=version)

        before = WorkflowState(
            ticket.status, ticket.resolution, ticket.resolved_at, ticket.closed_at
        )
        result = apply_transition(
            rule, before, resolution=resolution, comment=comment, now=self._clock()
        )
        after = result.state
        ticket.status, ticket.resolution = after.status, after.resolution
        ticket.resolved_at, ticket.closed_at = after.resolved_at, after.closed_at
        self._record_change(ticket, actor, workflow_changes(before, after))
        mentioned_ids: tuple[UUID, ...] = ()
        if result.comment is not None:
            written = self._comments.write_comment(ticket, author=actor, body=result.comment)
            mentioned_ids = written.mentioned_user_ids
        # One notification per person for the transition; its comment adds no `commented` kind.
        self._notifications.notify(
            event_for_transition(action), ticket=ticket, actor=actor, mentioned_ids=mentioned_ids
        )
        self._session.commit()
        return self._describe(ticket, actor)

    def delete_ticket(self, *, actor: User, key: str) -> None:
        """Soft delete; the number stays taken and the ticket disappears everywhere."""
        ticket = require_ticket(self._tickets, key, for_update=True)
        ensure_can_delete(access_to(ticket, actor))
        ticket.deleted_at = self._clock()
        self._history.add(
            [TicketHistory(ticket_id=ticket.id, actor_id=actor.id, field=HistoryField.DELETED)]
        )
        self._session.commit()

    def watch(self, *, actor: User, key: str) -> None:
        ticket = require_ticket(self._tickets, key)
        self._watchers.add([(ticket.id, actor.id)])
        self._session.commit()

    def unwatch(self, *, actor: User, key: str) -> None:
        ticket = require_ticket(self._tickets, key)
        self._watchers.remove(ticket.id, actor.id)
        self._session.commit()

    def list_history(
        self, *, key: str, page: int, page_size: int
    ) -> tuple[list[HistoryEntryDetails], int]:
        """Oldest first; assignee entries carry the people they name."""
        ticket = require_ticket(self._tickets, key)
        entries, total = self._history.list_for_ticket(
            ticket.id, offset=(page - 1) * page_size, limit=page_size
        )
        people = self._users.get_many(_assignee_ids(entries))
        details = [
            HistoryEntryDetails(
                history=entry,
                old_user=_person(entry, entry.old_value, people),
                new_user=_person(entry, entry.new_value, people),
            )
            for entry in entries
        ]
        return details, total

    def _record_change(self, ticket: Ticket, actor: User, changes: list[FieldChange]) -> None:
        """Every recorded change bumps the version once, for optimistic locking."""
        self._history.add(
            TicketHistory(
                ticket_id=ticket.id,
                actor_id=actor.id,
                field=change.field,
                old_value=change.old_value,
                new_value=change.new_value,
            )
            for change in changes
        )
        ticket.version += 1

    def _describe(self, ticket: Ticket, actor: User) -> TicketDetails:
        counts = self._tickets.activity_counts(ticket.id, actor.id)
        return TicketDetails(
            ticket=ticket,
            watcher_count=counts.watcher_count,
            is_watching=counts.is_watching,
            comment_count=counts.comment_count,
            attachment_count=counts.attachment_count,
            permissions=ticket_permissions(access_to(ticket, actor), ticket.status),
        )


def _normalized(edits: TicketEdits) -> TicketEdits:
    if edits.description is None:
        return edits
    return replace(edits, description=normalize_ticket_description(edits.description))


def _assignee_ids(entries: Sequence[TicketHistory]) -> set[UUID]:
    return {
        UUID(value)
        for entry in entries
        if entry.field == HistoryField.ASSIGNEE
        for value in (entry.old_value, entry.new_value)
        if value is not None
    }


def _person(entry: TicketHistory, value: str | None, people: dict[UUID, User]) -> User | None:
    if entry.field != HistoryField.ASSIGNEE or value is None:
        return None
    return people.get(UUID(value))
