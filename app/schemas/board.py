from typing import Self
from uuid import UUID

from pydantic import BaseModel

from app.domain.board import BoardColumnId
from app.domain.enums import (
    TicketAction,
    TicketPriority,
    TicketResolution,
    TicketStatus,
    TicketType,
)
from app.schemas.common import UtcDateTime
from app.schemas.user import UserSummaryOut
from app.services.board_service import BoardCard, BoardColumnDetails, BoardDetails


class BoardProjectOut(BaseModel):
    id: UUID
    key: str
    name: str
    archived_at: UtcDateTime | None


class BoardCardOut(BaseModel):
    """`transitions` lists the workflow actions the viewer may run; empty on archived projects."""

    id: UUID
    key: str
    title: str
    type: TicketType
    priority: TicketPriority
    status: TicketStatus
    resolution: TicketResolution | None
    assignee: UserSummaryOut
    version: int
    updated_at: UtcDateTime
    transitions: list[TicketAction]

    @classmethod
    def from_card(cls, card: BoardCard) -> Self:
        ticket = card.ticket
        return cls(
            id=ticket.id,
            key=ticket.key,
            title=ticket.title,
            type=ticket.type,
            priority=ticket.priority,
            status=ticket.status,
            resolution=ticket.resolution,
            assignee=UserSummaryOut.model_validate(ticket.assignee),
            version=ticket.version,
            updated_at=ticket.updated_at,
            transitions=list(card.transitions),
        )


class BoardColumnOut(BaseModel):
    """`tickets` holds at most `BOARD_COLUMN_LIMIT` cards; `total` counts all of them."""

    id: BoardColumnId
    name: str
    statuses: list[TicketStatus]
    tickets: list[BoardCardOut]
    total: int

    @classmethod
    def from_details(cls, details: BoardColumnDetails) -> Self:
        column = details.column
        return cls(
            id=column.id,
            name=column.name,
            statuses=list(column.statuses),
            tickets=[BoardCardOut.from_card(card) for card in details.cards],
            total=details.total,
        )


class BoardOut(BaseModel):
    project: BoardProjectOut
    columns: list[BoardColumnOut]

    @classmethod
    def from_details(cls, details: BoardDetails) -> Self:
        project = details.project
        return cls(
            project=BoardProjectOut(
                id=project.id,
                key=project.key,
                name=project.name,
                archived_at=project.archived_at,
            ),
            columns=[BoardColumnOut.from_details(column) for column in details.columns],
        )
