from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.clock import Clock, utc_now
from app.core.constants import BOARD_COLUMN_LIMIT
from app.core.errors import NotFoundError
from app.domain.board import (
    BOARD_COLUMNS,
    BoardColumn,
    BoardColumnId,
    closed_visible_since,
    column_for_status,
)
from app.domain.enums import TicketAction
from app.domain.projects import normalize_project_key
from app.domain.tickets import resolve_person_filter
from app.domain.workflow import allowed_transitions
from app.models import Project, Ticket, User
from app.repositories.board_repository import BoardQuery, BoardRepository, BoardTicket
from app.repositories.project_repository import ProjectRepository
from app.services.project_service import PROJECT_NOT_FOUND_DETAIL
from app.services.ticket_lookup import access_to
from app.services.ticket_service import ASSIGNEE_FILTER_FIELD

EMPTY_COLUMN_TOTAL = 0


@dataclass(frozen=True)
class BoardCard:
    """A ticket and the workflow actions the viewer may run on it."""

    ticket: Ticket
    transitions: tuple[TicketAction, ...]


@dataclass(frozen=True)
class BoardColumnDetails:
    column: BoardColumn
    cards: list[BoardCard]
    total: int


@dataclass(frozen=True)
class BoardDetails:
    project: Project
    columns: list[BoardColumnDetails]


class BoardService:
    def __init__(self, session: Session, clock: Clock = utc_now) -> None:
        self._projects = ProjectRepository(session)
        self._board = BoardRepository(session)
        self._clock = clock

    def get_board(self, *, actor: User, key: str, assignee: str | None) -> BoardDetails:
        """Any staff member can read any board; the filter is checked before the project."""
        assignee_id = resolve_person_filter(
            assignee, viewer_id=actor.id, field=ASSIGNEE_FILTER_FIELD
        )
        project = self._projects.get_by_key(normalize_project_key(key))
        if project is None:
            raise NotFoundError(PROJECT_NOT_FOUND_DETAIL)

        rows = self._board.list_cards(
            BoardQuery(
                project_id=project.id,
                closed_visible_since=closed_visible_since(self._clock()),
                column_limit=BOARD_COLUMN_LIMIT,
                assignee_id=assignee_id,
            )
        )
        return BoardDetails(project=project, columns=_columns(rows, actor))


def _columns(rows: list[BoardTicket], actor: User) -> list[BoardColumnDetails]:
    """Every column in board order, empty ones included; rows arrive in card order."""
    grouped: dict[BoardColumnId, list[BoardTicket]] = defaultdict(list)
    for row in rows:
        grouped[column_for_status(row.ticket.status).id].append(row)
    return [_column(column, grouped[column.id], actor) for column in BOARD_COLUMNS]


def _column(column: BoardColumn, rows: list[BoardTicket], actor: User) -> BoardColumnDetails:
    cards = [
        BoardCard(
            ticket=row.ticket,
            transitions=allowed_transitions(access_to(row.ticket, actor), row.ticket.status),
        )
        for row in rows
    ]
    total = rows[0].column_total if rows else EMPTY_COLUMN_TOTAL
    return BoardColumnDetails(column=column, cards=cards, total=total)
