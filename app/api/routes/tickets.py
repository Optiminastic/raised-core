from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import CurrentUser, get_ticket_service
from app.api.pagination import FIRST_PAGE, PageNumber, PageSize
from app.core.constants import DEFAULT_PAGE_SIZE, SEARCH_QUERY_MAX_LENGTH
from app.domain.enums import SortOrder, TicketPriority, TicketSort, TicketStatus, TicketType
from app.domain.tickets import TicketEdits
from app.schemas.common import Page
from app.schemas.ticket import (
    AssignTicketIn,
    CreateTicketIn,
    TicketDetailOut,
    TicketHistoryEntryOut,
    TicketSummaryOut,
    TransitionTicketIn,
    UpdateTicketIn,
)
from app.services.ticket_service import TicketListRequest, TicketService

router = APIRouter(prefix="/tickets", tags=["tickets"])

TicketServiceDep = Annotated[TicketService, Depends(get_ticket_service)]


@router.get("", response_model=Page[TicketSummaryOut])
def list_tickets(
    actor: CurrentUser,
    service: TicketServiceDep,
    project: Annotated[list[str] | None, Query()] = None,
    status: Annotated[list[TicketStatus] | None, Query()] = None,
    ticket_type: Annotated[list[TicketType] | None, Query(alias="type")] = None,
    priority: Annotated[list[TicketPriority] | None, Query()] = None,
    assignee: Annotated[str | None, Query(description="me or a user id")] = None,
    reporter: Annotated[str | None, Query(description="me or a user id")] = None,
    watching: bool = False,
    q: Annotated[str | None, Query(max_length=SEARCH_QUERY_MAX_LENGTH)] = None,
    sort: TicketSort = TicketSort.UPDATED_AT,
    order: SortOrder = SortOrder.DESC,
    page: PageNumber = FIRST_PAGE,
    page_size: PageSize = DEFAULT_PAGE_SIZE,
) -> Page[TicketSummaryOut]:
    request = TicketListRequest(
        project_keys=project or (),
        statuses=status or (),
        types=ticket_type or (),
        priorities=priority or (),
        assignee=assignee,
        reporter=reporter,
        watching=watching,
        query=q,
        sort=sort,
        order=order,
    )
    tickets, total = service.list_tickets(
        actor=actor, request=request, page=page, page_size=page_size
    )
    return Page[TicketSummaryOut](
        items=[TicketSummaryOut.model_validate(ticket) for ticket in tickets],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=TicketDetailOut, status_code=HTTPStatus.CREATED)
def create_ticket(
    payload: CreateTicketIn, actor: CurrentUser, service: TicketServiceDep
) -> TicketDetailOut:
    details = service.create_ticket(
        actor=actor,
        project_key=payload.project_key,
        title=payload.title,
        description=payload.description,
        type=payload.type,
        priority=payload.priority,
    )
    return TicketDetailOut.from_details(details)


@router.get("/{key}", response_model=TicketDetailOut)
def get_ticket(key: str, actor: CurrentUser, service: TicketServiceDep) -> TicketDetailOut:
    return TicketDetailOut.from_details(service.get_ticket(actor=actor, key=key))


@router.patch("/{key}", response_model=TicketDetailOut)
def update_ticket(
    key: str, payload: UpdateTicketIn, actor: CurrentUser, service: TicketServiceDep
) -> TicketDetailOut:
    edits = TicketEdits(
        title=payload.title,
        description=payload.description,
        type=payload.type,
        priority=payload.priority,
    )
    details = service.update_ticket(actor=actor, key=key, edits=edits, version=payload.version)
    return TicketDetailOut.from_details(details)


@router.delete("/{key}", status_code=HTTPStatus.NO_CONTENT)
def delete_ticket(key: str, actor: CurrentUser, service: TicketServiceDep) -> None:
    service.delete_ticket(actor=actor, key=key)


@router.put("/{key}/assignee", response_model=TicketDetailOut)
def assign_ticket(
    key: str, payload: AssignTicketIn, actor: CurrentUser, service: TicketServiceDep
) -> TicketDetailOut:
    details = service.assign_ticket(
        actor=actor, key=key, assignee_id=payload.assignee_id, version=payload.version
    )
    return TicketDetailOut.from_details(details)


@router.post("/{key}/transitions", response_model=TicketDetailOut)
def transition_ticket(
    key: str, payload: TransitionTicketIn, actor: CurrentUser, service: TicketServiceDep
) -> TicketDetailOut:
    details = service.transition_ticket(
        actor=actor,
        key=key,
        action=payload.action,
        resolution=payload.resolution,
        comment=payload.comment,
        version=payload.version,
    )
    return TicketDetailOut.from_details(details)


@router.get("/{key}/history", response_model=Page[TicketHistoryEntryOut])
def list_history(
    key: str,
    _: CurrentUser,
    service: TicketServiceDep,
    page: PageNumber = FIRST_PAGE,
    page_size: PageSize = DEFAULT_PAGE_SIZE,
) -> Page[TicketHistoryEntryOut]:
    entries, total = service.list_history(key=key, page=page, page_size=page_size)
    return Page[TicketHistoryEntryOut](
        items=[TicketHistoryEntryOut.from_details(entry) for entry in entries],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.put("/{key}/watch", status_code=HTTPStatus.NO_CONTENT)
def watch_ticket(key: str, actor: CurrentUser, service: TicketServiceDep) -> None:
    service.watch(actor=actor, key=key)


@router.delete("/{key}/watch", status_code=HTTPStatus.NO_CONTENT)
def unwatch_ticket(key: str, actor: CurrentUser, service: TicketServiceDep) -> None:
    service.unwatch(actor=actor, key=key)
