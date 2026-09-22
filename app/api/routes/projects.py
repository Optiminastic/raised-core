from http import HTTPStatus
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from app.api.dependencies import CurrentUser, TechLead, get_project_service
from app.api.pagination import PageNumber, PageSize
from app.core.constants import DEFAULT_PAGE_SIZE
from app.schemas.common import Page
from app.schemas.project import (
    AddProjectMemberIn,
    CreateProjectIn,
    ProjectMemberOut,
    ProjectOut,
    UpdateProjectIn,
)
from app.services.project_service import ProjectChanges, ProjectService

router = APIRouter(prefix="/projects", tags=["projects"])

ProjectServiceDep = Annotated[ProjectService, Depends(get_project_service)]


@router.get("", response_model=Page[ProjectOut])
def list_projects(
    actor: CurrentUser,
    service: ProjectServiceDep,
    include_archived: bool = False,
    page: PageNumber = 1,
    page_size: PageSize = DEFAULT_PAGE_SIZE,
) -> Page[ProjectOut]:
    projects, total = service.list_projects(
        actor=actor, include_archived=include_archived, page=page, page_size=page_size
    )
    return Page[ProjectOut](
        items=[ProjectOut.from_details(details) for details in projects],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=ProjectOut, status_code=HTTPStatus.CREATED)
def create_project(
    payload: CreateProjectIn, actor: TechLead, service: ProjectServiceDep
) -> ProjectOut:
    details = service.create_project(
        actor=actor,
        key=payload.key,
        name=payload.name,
        description=payload.description,
        lead_id=payload.lead_id,
    )
    return ProjectOut.from_details(details)


@router.get("/{key}", response_model=ProjectOut)
def get_project(key: str, actor: CurrentUser, service: ProjectServiceDep) -> ProjectOut:
    return ProjectOut.from_details(service.get_project(actor=actor, key=key))


@router.patch("/{key}", response_model=ProjectOut)
def update_project(
    key: str, payload: UpdateProjectIn, actor: TechLead, service: ProjectServiceDep
) -> ProjectOut:
    changes = ProjectChanges(
        name=payload.name,
        description=payload.description,
        update_description="description" in payload.model_fields_set,
        lead_id=payload.lead_id,
        archived=payload.archived,
    )
    return ProjectOut.from_details(service.update_project(actor=actor, key=key, changes=changes))


@router.get("/{key}/members", response_model=Page[ProjectMemberOut])
def list_members(
    key: str,
    _: CurrentUser,
    service: ProjectServiceDep,
    page: PageNumber = 1,
    page_size: PageSize = DEFAULT_PAGE_SIZE,
) -> Page[ProjectMemberOut]:
    members, total = service.list_members(key=key, page=page, page_size=page_size)
    return Page[ProjectMemberOut](
        items=[ProjectMemberOut.model_validate(details) for details in members],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("/{key}/members", response_model=ProjectMemberOut, status_code=HTTPStatus.CREATED)
def add_member(
    key: str, payload: AddProjectMemberIn, actor: CurrentUser, service: ProjectServiceDep
) -> ProjectMemberOut:
    details = service.add_member(actor=actor, key=key, user_id=payload.user_id)
    return ProjectMemberOut.model_validate(details)


@router.delete("/{key}/members/{user_id}", status_code=HTTPStatus.NO_CONTENT)
def remove_member(key: str, user_id: UUID, actor: CurrentUser, service: ProjectServiceDep) -> None:
    service.remove_member(actor=actor, key=key, user_id=user_id)
