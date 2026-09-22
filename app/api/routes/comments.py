from http import HTTPStatus
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from app.api.dependencies import CurrentUser, get_comment_service
from app.api.pagination import FIRST_PAGE, PageNumber, PageSize
from app.core.constants import DEFAULT_PAGE_SIZE
from app.schemas.comment import CommentOut, CreateCommentIn, UpdateCommentIn
from app.schemas.common import Page
from app.services.comment_service import CommentService

router = APIRouter(tags=["comments"])

CommentServiceDep = Annotated[CommentService, Depends(get_comment_service)]


@router.get("/tickets/{key}/comments", response_model=Page[CommentOut])
def list_comments(
    key: str,
    actor: CurrentUser,
    service: CommentServiceDep,
    page: PageNumber = FIRST_PAGE,
    page_size: PageSize = DEFAULT_PAGE_SIZE,
) -> Page[CommentOut]:
    comments, total = service.list_comments(actor=actor, key=key, page=page, page_size=page_size)
    return Page[CommentOut](
        items=[CommentOut.from_details(details) for details in comments],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("/tickets/{key}/comments", response_model=CommentOut, status_code=HTTPStatus.CREATED)
def add_comment(
    key: str, payload: CreateCommentIn, actor: CurrentUser, service: CommentServiceDep
) -> CommentOut:
    saved = service.add_comment(actor=actor, key=key, body=payload.body)
    return CommentOut.from_details(saved.details)


@router.patch("/comments/{comment_id}", response_model=CommentOut)
def edit_comment(
    comment_id: UUID, payload: UpdateCommentIn, actor: CurrentUser, service: CommentServiceDep
) -> CommentOut:
    saved = service.edit_comment(actor=actor, comment_id=comment_id, body=payload.body)
    return CommentOut.from_details(saved.details)


@router.delete("/comments/{comment_id}", status_code=HTTPStatus.NO_CONTENT)
def delete_comment(comment_id: UUID, actor: CurrentUser, service: CommentServiceDep) -> None:
    service.delete_comment(actor=actor, comment_id=comment_id)
