from collections.abc import Collection, Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    and_,
    case,
    exists,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.orm import Session
from sqlalchemy.orm.util import identity_key

from app.domain.enums import SortOrder, TicketSort, TicketStatus
from app.domain.tickets import (
    PRIORITY_SORT_ORDER,
    STATUS_SORT_ORDER,
    UNRESOLVED_STATUSES,
    TicketListFilters,
    TicketSearch,
)
from app.models import Project, Ticket, TicketAttachment, TicketComment, TicketWatcher
from app.repositories.search import LIKE_ESCAPE_CHARACTER, contains_pattern

EXACT_KEY_MATCH_RANK = 0
OTHER_MATCH_RANK = 1


@dataclass(frozen=True)
class TicketActivityCounts:
    watcher_count: int
    is_watching: bool
    comment_count: int
    attachment_count: int


@dataclass(frozen=True)
class Reassignment:
    ticket_id: UUID
    new_assignee_id: UUID


def _rank(column: ColumnElement[object], ordered_values: Sequence[object]) -> ColumnElement[int]:
    return case({value: rank for rank, value in enumerate(ordered_values)}, value=column)


SORT_EXPRESSIONS: dict[TicketSort, ColumnElement[object]] = {
    TicketSort.UPDATED_AT: Ticket.updated_at,
    TicketSort.CREATED_AT: Ticket.created_at,
    TicketSort.PRIORITY: _rank(Ticket.priority, PRIORITY_SORT_ORDER),
    TicketSort.STATUS: _rank(Ticket.status, STATUS_SORT_ORDER),
}


class TicketRepository:
    """Tickets that are soft-deleted are invisible to every query here."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_key(
        self, project_key: str, number: int, *, for_update: bool = False
    ) -> Ticket | None:
        """Pass a normalized project key. `for_update` locks the ticket row and reloads it."""
        statement = select(Ticket).where(_key_condition(project_key, number), _not_deleted())
        if for_update:
            statement = statement.with_for_update(of=Ticket).execution_options(
                populate_existing=True
            )
        return self._session.scalar(statement)

    def add(self, ticket: Ticket) -> None:
        self._session.add(ticket)
        self._session.flush()

    def search(
        self,
        filters: TicketListFilters,
        *,
        sort: TicketSort,
        order: SortOrder,
        offset: int,
        limit: int,
    ) -> tuple[list[Ticket], int]:
        conditions = _filter_conditions(filters)
        total = self._session.scalar(select(func.count()).select_from(Ticket).where(*conditions))
        tickets = self._session.scalars(
            select(Ticket)
            .where(*conditions)
            .order_by(*_ordering(filters.search, sort, order))
            .offset(offset)
            .limit(limit)
        ).all()
        return list(tickets), total or 0

    def activity_counts(self, ticket_id: UUID, viewer_id: UUID) -> TicketActivityCounts:
        watchers = select(func.count()).where(TicketWatcher.ticket_id == ticket_id)
        watching = exists().where(
            TicketWatcher.ticket_id == ticket_id, TicketWatcher.user_id == viewer_id
        )
        comments = select(func.count()).where(
            TicketComment.ticket_id == ticket_id, TicketComment.deleted_at.is_(None)
        )
        attachments = select(func.count()).where(
            TicketAttachment.ticket_id == ticket_id, TicketAttachment.deleted_at.is_(None)
        )
        row = self._session.execute(
            select(
                watchers.scalar_subquery(),
                watching,
                comments.scalar_subquery(),
                attachments.scalar_subquery(),
            )
        ).one()
        return TicketActivityCounts(
            watcher_count=row[0],
            is_watching=bool(row[1]),
            comment_count=row[2],
            attachment_count=row[3],
        )

    def unresolved_counts(self, project_ids: Sequence[UUID]) -> dict[UUID, int]:
        if not project_ids:
            return {}
        rows = self._session.execute(
            select(Ticket.project_id, func.count())
            .where(
                Ticket.project_id.in_(project_ids),
                Ticket.status.in_(UNRESOLVED_STATUSES),
                _not_deleted(),
            )
            .group_by(Ticket.project_id)
        ).all()
        return {project_id: count for project_id, count in rows}

    def touch(self, ticket_id: UUID) -> None:
        """Mark activity on a ticket (updated_at) without changing its version."""
        self._session.execute(
            update(Ticket)
            .where(Ticket.id == ticket_id)
            .values(updated_at=func.clock_timestamp())
            .execution_options(synchronize_session="fetch")
        )

    def reassign(
        self,
        *,
        from_assignee_id: UUID,
        statuses: Collection[TicketStatus],
        project_id: UUID | None = None,
        to_assignee_id: UUID | None = None,
    ) -> list[Reassignment]:
        """Move matching tickets in one statement and bump their versions.

        `project_id` None means every project; `to_assignee_id` None means each ticket's lead.
        """
        conditions = [
            Ticket.assignee_id == from_assignee_id,
            Ticket.status.in_(statuses),
            _not_deleted(),
        ]
        if project_id is not None:
            conditions.append(Ticket.project_id == project_id)
        new_assignee = (
            to_assignee_id
            if to_assignee_id is not None
            else select(Project.lead_id)
            .where(Project.id == Ticket.project_id)
            .scalar_subquery()
            .correlate(Ticket)
        )
        rows = self._session.execute(
            update(Ticket)
            .where(*conditions)
            .values(assignee_id=new_assignee, version=Ticket.version + 1)
            .returning(Ticket.id, Ticket.assignee_id)
            .execution_options(synchronize_session="fetch")
        ).all()
        moved = [Reassignment(ticket_id=row[0], new_assignee_id=row[1]) for row in rows]
        self._expire_loaded_assignees([item.ticket_id for item in moved])
        return moved

    def _expire_loaded_assignees(self, ticket_ids: Sequence[UUID]) -> None:
        """Synchronizing refreshes assignee_id on loaded tickets but not the loaded assignee."""
        for ticket_id in ticket_ids:
            loaded = self._session.identity_map.get(identity_key(Ticket, ticket_id))
            if loaded is not None:
                self._session.expire(loaded, ["assignee"])


def _not_deleted() -> ColumnElement[bool]:
    return Ticket.deleted_at.is_(None)


def _key_condition(project_key: str, number: int) -> ColumnElement[bool]:
    project_id = select(Project.id).where(Project.key == project_key).scalar_subquery()
    return and_(Ticket.project_id == project_id, Ticket.number == number)


def _search_condition(search: TicketSearch) -> ColumnElement[bool]:
    """Title and description contain the text; a key-shaped query also matches that ticket.

    Text search still runs for key-shaped text, so terms such as `UTF-8` find tickets too.
    """
    pattern = contains_pattern(search.text)
    text_match = or_(
        Ticket.title.ilike(pattern, escape=LIKE_ESCAPE_CHARACTER),
        Ticket.description.ilike(pattern, escape=LIKE_ESCAPE_CHARACTER),
    )
    if search.key is None:
        return text_match
    return or_(_key_condition(*search.key), text_match)


def _filter_conditions(filters: TicketListFilters) -> list[ColumnElement[bool]]:
    conditions = [_not_deleted()]
    if filters.project_keys:
        project_ids = select(Project.id).where(Project.key.in_(filters.project_keys))
        conditions.append(Ticket.project_id.in_(project_ids))
    if filters.statuses:
        conditions.append(Ticket.status.in_(filters.statuses))
    if filters.types:
        conditions.append(Ticket.type.in_(filters.types))
    if filters.priorities:
        conditions.append(Ticket.priority.in_(filters.priorities))
    if filters.assignee_id is not None:
        conditions.append(Ticket.assignee_id == filters.assignee_id)
    if filters.reporter_id is not None:
        conditions.append(Ticket.reporter_id == filters.reporter_id)
    if filters.watcher_id is not None:
        conditions.append(
            exists().where(
                TicketWatcher.ticket_id == Ticket.id,
                TicketWatcher.user_id == filters.watcher_id,
            )
        )
    if filters.search is not None:
        conditions.append(_search_condition(filters.search))
    return conditions


def _ordering(
    search: TicketSearch | None, sort: TicketSort, order: SortOrder
) -> list[ColumnElement[object]]:
    """The exact key match first, then the requested sort, then stable tie-breakers."""
    primary = SORT_EXPRESSIONS[sort]
    clauses: list[ColumnElement[object]] = []
    if search is not None and search.key is not None:
        clauses.append(
            case((_key_condition(*search.key), EXACT_KEY_MATCH_RANK), else_=OTHER_MATCH_RANK)
        )
    clauses.append(primary.asc() if order == SortOrder.ASC else primary.desc())
    clauses.extend([Ticket.updated_at.desc(), Ticket.id])
    return clauses
