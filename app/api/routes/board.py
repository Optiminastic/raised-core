from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import CurrentUser, get_board_service
from app.schemas.board import BoardOut
from app.services.board_service import BoardService

router = APIRouter(prefix="/projects", tags=["board"])

BoardServiceDep = Annotated[BoardService, Depends(get_board_service)]


@router.get("/{key}/board", response_model=BoardOut)
def get_board(
    key: str,
    actor: CurrentUser,
    service: BoardServiceDep,
    assignee: Annotated[str | None, Query(description="me or a user id")] = None,
) -> BoardOut:
    return BoardOut.from_details(service.get_board(actor=actor, key=key, assignee=assignee))
