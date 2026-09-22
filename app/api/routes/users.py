from http import HTTPStatus
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import CurrentUser, TechLead, get_user_service
from app.core.constants import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, SEARCH_QUERY_MAX_LENGTH
from app.domain.enums import UserStatus
from app.models import User
from app.schemas.common import Page
from app.schemas.user import InviteUserIn, UpdateUserIn, UserOut
from app.services.user_service import UserService

router = APIRouter(prefix="/users", tags=["users"])

UserServiceDep = Annotated[UserService, Depends(get_user_service)]


@router.get("", response_model=Page[UserOut])
def list_users(
    _: CurrentUser,
    service: UserServiceDep,
    q: Annotated[str | None, Query(max_length=SEARCH_QUERY_MAX_LENGTH)] = None,
    status: Annotated[list[UserStatus] | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
) -> Page[UserOut]:
    users, total = service.list_users(query=q, statuses=status, page=page, page_size=page_size)
    return Page[UserOut](
        items=[UserOut.model_validate(user) for user in users],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=UserOut, status_code=HTTPStatus.CREATED)
def invite_user(payload: InviteUserIn, _: TechLead, service: UserServiceDep) -> User:
    return service.invite_user(email=payload.email, display_name=payload.display_name)


@router.patch("/{user_id}", response_model=UserOut)
def update_user(
    user_id: UUID, payload: UpdateUserIn, actor: TechLead, service: UserServiceDep
) -> User:
    return service.update_user(
        actor=actor,
        user_id=user_id,
        status=UserStatus(payload.status) if payload.status else None,
        is_tech_lead=payload.is_tech_lead,
    )
