from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import Clock, utc_now
from app.core.errors import (
    AlreadyProjectMemberError,
    AppError,
    ConflictError,
    FieldError,
    ForbiddenError,
    NotFoundError,
    ProjectKeyTakenError,
    ProjectNameTakenError,
    ValidationError,
)
from app.domain.projects import (
    PROJECT_KEY_FORMAT_MESSAGE,
    can_edit_project,
    can_join_project,
    can_manage_members,
    ensure_member_removable,
    ensure_project_active,
    is_valid_project_key,
    next_archived_at,
    normalize_description,
    normalize_project_key,
)
from app.models import Project, ProjectMember, User
from app.repositories.project_repository import ProjectRepository
from app.repositories.ticket_repository import TicketRepository
from app.repositories.user_repository import UserRepository
from app.services.ticket_reassignment import TicketReassignments
from app.services.user_service import USER_NOT_FOUND_DETAIL

PROJECT_NOT_FOUND_DETAIL = "Project not found."
NOT_A_MEMBER_DETAIL = "This user is not a member of the project."
USER_DEACTIVATED_DETAIL = "This user is deactivated."
MANAGE_MEMBERS_FORBIDDEN_DETAIL = "Only the project lead or the tech lead can manage members."
PROJECT_TAKEN_DETAIL = "A project with this key or name already exists."
KEY_FIELD = "key"
LEAD_ID_FIELD = "lead_id"
USER_ID_FIELD = "user_id"


@dataclass(frozen=True)
class ProjectDetails:
    project: Project
    member_count: int
    open_ticket_count: int
    can_edit: bool
    can_manage_members: bool


@dataclass(frozen=True)
class MemberDetails:
    user: User
    is_lead: bool
    added_at: datetime


@dataclass(frozen=True)
class ProjectChanges:
    """Requested edits; None means unchanged, except description, which uses the flag."""

    name: str | None = None
    description: str | None = None
    update_description: bool = False
    lead_id: UUID | None = None
    archived: bool | None = None


class ProjectService:
    def __init__(self, session: Session, clock: Clock = utc_now) -> None:
        self._session = session
        self._projects = ProjectRepository(session)
        self._users = UserRepository(session)
        self._tickets = TicketRepository(session)
        self._reassignments = TicketReassignments(session)
        self._clock = clock

    def list_projects(
        self, *, actor: User, include_archived: bool, page: int, page_size: int
    ) -> tuple[list[ProjectDetails], int]:
        projects, total = self._projects.search(
            include_archived=include_archived, offset=(page - 1) * page_size, limit=page_size
        )
        project_ids = [project.id for project in projects]
        member_counts = self._projects.member_counts(project_ids)
        open_counts = self._tickets.unresolved_counts(project_ids)
        details = [
            self._details(
                project,
                actor,
                member_count=member_counts.get(project.id, 0),
                open_ticket_count=open_counts.get(project.id, 0),
            )
            for project in projects
        ]
        return details, total

    def get_project(self, *, actor: User, key: str) -> ProjectDetails:
        return self._describe(self._require_project(key), actor)

    def create_project(
        self,
        *,
        actor: User,
        key: str,
        name: str,
        description: str | None,
        lead_id: UUID,
    ) -> ProjectDetails:
        normalized_key = normalize_project_key(key)
        if not is_valid_project_key(normalized_key):
            raise ValidationError([FieldError(KEY_FIELD, PROJECT_KEY_FORMAT_MESSAGE)])
        lead = self._require_joinable_user(lead_id, field=LEAD_ID_FIELD)
        if self._projects.key_exists(normalized_key):
            raise ProjectKeyTakenError()
        if self._projects.name_exists(name):
            raise ProjectNameTakenError()

        project = Project(
            key=normalized_key,
            name=name,
            description=normalize_description(description),
            lead=lead,
        )
        self._projects.add(project)
        self._projects.add_member(project, lead)
        self._commit(on_conflict=ConflictError(PROJECT_TAKEN_DETAIL))
        return self._describe(project, actor)

    def update_project(self, *, actor: User, key: str, changes: ProjectChanges) -> ProjectDetails:
        """Tech lead edits; allowed on archived projects so they can be renamed or restored.

        The project row is locked so a lead change and a ticket create cannot interleave.
        """
        project = self._require_project(key, for_update=True)
        # Validation reads must not flush half-applied edits; the commit below handles conflicts.
        with self._session.no_autoflush:
            self._apply_changes(project, changes, actor)
        self._commit(on_conflict=ConflictError(PROJECT_TAKEN_DETAIL))
        return self._describe(project, actor)

    def list_members(
        self, *, key: str, page: int, page_size: int
    ) -> tuple[list[MemberDetails], int]:
        project = self._require_project(key)
        members, total = self._projects.list_members(
            project.id, offset=(page - 1) * page_size, limit=page_size
        )
        return [self._member_details(project, member) for member in members], total

    def add_member(self, *, actor: User, key: str, user_id: UUID) -> MemberDetails:
        project = self._require_member_changes_allowed(actor, key)
        user = self._require_joinable_user(user_id, field=USER_ID_FIELD)
        if self._projects.get_member(project.id, user.id) is not None:
            raise AlreadyProjectMemberError()

        member = self._projects.add_member(project, user)
        self._commit(on_conflict=AlreadyProjectMemberError())
        return self._member_details(project, member)

    def remove_member(self, *, actor: User, key: str, user_id: UUID) -> None:
        project = self._require_member_changes_allowed(actor, key)
        ensure_member_removable(user_id=user_id, lead_id=project.lead_id)
        member = self._projects.get_member(project.id, user_id)
        if member is None:
            raise NotFoundError(NOT_A_MEMBER_DETAIL)

        self._reassignments.after_member_removed(
            project_id=project.id, user_id=user_id, lead_id=project.lead_id, actor_id=actor.id
        )
        self._projects.remove_member(member)
        self._session.commit()

    def _apply_changes(self, project: Project, changes: ProjectChanges, actor: User) -> None:
        if changes.name is not None:
            self._rename(project, changes.name)
        if changes.update_description:
            project.description = normalize_description(changes.description)
        if changes.lead_id is not None:
            self._change_lead(project, changes.lead_id, actor)
        if changes.archived is not None:
            project.archived_at = next_archived_at(
                current=project.archived_at, archive=changes.archived, now=self._clock()
            )

    def _rename(self, project: Project, name: str) -> None:
        if self._projects.name_exists(name, excluding_id=project.id):
            raise ProjectNameTakenError()
        project.name = name

    def _change_lead(self, project: Project, lead_id: UUID, actor: User) -> None:
        """The new lead joins the project if needed; the previous lead stays a member.

        Open tickets assigned to the previous lead move to the new lead.
        """
        lead = self._require_joinable_user(lead_id, field=LEAD_ID_FIELD)
        if lead.id == project.lead_id:
            return
        if self._projects.get_member(project.id, lead.id) is None:
            self._projects.add_member(project, lead)
        self._reassignments.after_lead_change(
            project_id=project.id,
            old_lead_id=project.lead_id,
            new_lead_id=lead.id,
            actor_id=actor.id,
        )
        project.lead = lead

    def _require_project(self, key: str, *, for_update: bool = False) -> Project:
        project = self._projects.get_by_key(normalize_project_key(key), for_update=for_update)
        if project is None:
            raise NotFoundError(PROJECT_NOT_FOUND_DETAIL)
        return project

    def _require_member_changes_allowed(self, actor: User, key: str) -> Project:
        project = self._require_project(key)
        if not can_manage_members(
            actor_id=actor.id, actor_is_tech_lead=actor.is_tech_lead, lead_id=project.lead_id
        ):
            raise ForbiddenError(MANAGE_MEMBERS_FORBIDDEN_DETAIL)
        ensure_project_active(project.archived_at)
        return project

    def _require_joinable_user(self, user_id: UUID, *, field: str) -> User:
        user = self._users.get_by_id(user_id)
        if user is None:
            raise ValidationError([FieldError(field, USER_NOT_FOUND_DETAIL)])
        if not can_join_project(user.status):
            raise ValidationError([FieldError(field, USER_DEACTIVATED_DETAIL)])
        return user

    def _commit(self, *, on_conflict: AppError) -> None:
        """Commit; a unique violation means a concurrent request won the race."""
        try:
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise on_conflict from exc

    def _describe(self, project: Project, actor: User) -> ProjectDetails:
        member_counts = self._projects.member_counts([project.id])
        open_counts = self._tickets.unresolved_counts([project.id])
        return self._details(
            project,
            actor,
            member_count=member_counts.get(project.id, 0),
            open_ticket_count=open_counts.get(project.id, 0),
        )

    @staticmethod
    def _details(
        project: Project, actor: User, *, member_count: int, open_ticket_count: int
    ) -> ProjectDetails:
        return ProjectDetails(
            project=project,
            member_count=member_count,
            open_ticket_count=open_ticket_count,
            can_edit=can_edit_project(actor_is_tech_lead=actor.is_tech_lead),
            can_manage_members=can_manage_members(
                actor_id=actor.id, actor_is_tech_lead=actor.is_tech_lead, lead_id=project.lead_id
            ),
        )

    @staticmethod
    def _member_details(project: Project, member: ProjectMember) -> MemberDetails:
        return MemberDetails(
            user=member.user, is_lead=member.user_id == project.lead_id, added_at=member.created_at
        )
