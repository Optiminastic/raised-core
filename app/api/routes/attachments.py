import os
from http import HTTPStatus
from typing import Annotated, BinaryIO
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, UploadFile
from fastapi.responses import RedirectResponse

from app.api.dependencies import CurrentUser, get_attachment_service
from app.schemas.attachment import AttachmentListOut, AttachmentOut, AttachmentUploadOut
from app.services.attachment_service import AttachmentService, IncomingFile

router = APIRouter(tags=["attachments"])

AttachmentServiceDep = Annotated[AttachmentService, Depends(get_attachment_service)]

CACHE_CONTROL_HEADER = "Cache-Control"
NO_STORE = "no-store"


@router.get("/tickets/{key}/attachments", response_model=AttachmentListOut)
def list_attachments(
    key: str, actor: CurrentUser, service: AttachmentServiceDep
) -> AttachmentListOut:
    attachments = service.list_attachments(actor=actor, key=key)
    return AttachmentListOut(items=[AttachmentOut.from_details(item) for item in attachments])


@router.post(
    "/tickets/{key}/attachments",
    response_model=AttachmentUploadOut,
    status_code=HTTPStatus.CREATED,
)
def upload_attachments(
    key: str,
    actor: CurrentUser,
    service: AttachmentServiceDep,
    files: Annotated[list[UploadFile], File(description="Repeat the part once per file.")],
    comment_id: Annotated[UUID | None, Form()] = None,
) -> AttachmentUploadOut:
    result = service.upload_attachments(
        actor=actor,
        key=key,
        files=[_incoming(upload) for upload in files],
        comment_id=comment_id,
    )
    return AttachmentUploadOut.from_result(result)


@router.get(
    "/attachments/{attachment_id}/download",
    status_code=HTTPStatus.FOUND,
    response_class=RedirectResponse,
)
def download_attachment(
    attachment_id: UUID, _: CurrentUser, service: AttachmentServiceDep
) -> RedirectResponse:
    url = service.download_url(attachment_id=attachment_id)
    return RedirectResponse(
        url, status_code=HTTPStatus.FOUND, headers={CACHE_CONTROL_HEADER: NO_STORE}
    )


@router.delete("/attachments/{attachment_id}", status_code=HTTPStatus.NO_CONTENT)
def delete_attachment(
    attachment_id: UUID,
    actor: CurrentUser,
    service: AttachmentServiceDep,
    background_tasks: BackgroundTasks,
) -> None:
    removed = service.delete_attachment(actor=actor, attachment_id=attachment_id)
    background_tasks.add_task(service.remove_stored_object, removed)


def _incoming(upload: UploadFile) -> IncomingFile:
    return IncomingFile(
        file_name=upload.filename or "",
        content_type=upload.content_type,
        data=upload.file,
        size_bytes=_rewound_size(upload.file),
    )


def _rewound_size(data: BinaryIO) -> int:
    """The file's size in bytes, leaving it positioned at its start."""
    size = data.seek(0, os.SEEK_END)
    data.seek(0)
    return size
