from http import HTTPStatus
from uuid import UUID

from fastapi import APIRouter

from app.api.dependencies import CurrentUser, NotificationServiceDep
from app.api.pagination import FIRST_PAGE, PageNumber, PageSize
from app.core.constants import DEFAULT_PAGE_SIZE
from app.schemas.common import Page
from app.schemas.notification import NotificationOut, UnreadCountOut

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("", response_model=Page[NotificationOut])
def list_notifications(
    actor: CurrentUser,
    service: NotificationServiceDep,
    unread_only: bool = False,
    page: PageNumber = FIRST_PAGE,
    page_size: PageSize = DEFAULT_PAGE_SIZE,
) -> Page[NotificationOut]:
    entries, total = service.list_notifications(
        actor=actor, unread_only=unread_only, page=page, page_size=page_size
    )
    return Page[NotificationOut](
        items=[NotificationOut.from_entry(entry) for entry in entries],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/unread-count", response_model=UnreadCountOut)
def count_unread(actor: CurrentUser, service: NotificationServiceDep) -> UnreadCountOut:
    return UnreadCountOut(count=service.count_unread(actor=actor))


@router.post("/read-all", status_code=HTTPStatus.NO_CONTENT)
def mark_all_read(actor: CurrentUser, service: NotificationServiceDep) -> None:
    service.mark_all_read(actor=actor)


@router.post("/{notification_id}/read", status_code=HTTPStatus.NO_CONTENT)
def mark_read(notification_id: UUID, actor: CurrentUser, service: NotificationServiceDep) -> None:
    service.mark_read(actor=actor, notification_id=notification_id)
