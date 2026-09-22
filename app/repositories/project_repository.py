from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.orm import Session, contains_eager

from app.models import Project, ProjectMember, User


@dataclass(frozen=True)
class AllocatedTicketNumber:
    number: int
    lead_id: UUID


class ProjectRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_key(self, key: str, *, for_update: bool = False) -> Project | None:
        """Keys are stored uppercase; pass a normalized key. `for_update` locks the row."""
        statement = select(Project).where(Project.key == key)
        if for_update:
            statement = statement.with_for_update(of=Project).execution_options(
                populate_existing=True
            )
        return self._session.scalar(statement)

    def allocate_ticket_number(self, project_id: UUID) -> AllocatedTicketNumber | None:
        """Take the next ticket number of an active project; None when it is archived.

        The row lock serializes concurrent creates, and the returned lead is read under that
        lock, so a ticket never goes to a lead who was replaced a moment earlier.
        """
        row = self._session.execute(
            update(Project)
            .where(Project.id == project_id, Project.archived_at.is_(None))
            # A new ticket is not an edit of the project, so updated_at keeps its value.
            .values(
                next_ticket_number=Project.next_ticket_number + 1,
                updated_at=Project.updated_at,
            )
            .returning(Project.next_ticket_number - 1, Project.lead_id)
            .execution_options(synchronize_session="fetch")
        ).first()
        if row is None:
            return None
        return AllocatedTicketNumber(number=row[0], lead_id=row[1])

    def key_exists(self, key: str) -> bool:
        return bool(self._session.scalar(select(exists().where(Project.key == key))))

    def name_exists(self, name: str, *, excluding_id: UUID | None = None) -> bool:
        """Case-insensitive, matching the unique index on lower(name)."""
        conditions = [func.lower(Project.name) == func.lower(name)]
        if excluding_id is not None:
            conditions.append(Project.id != excluding_id)
        return bool(self._session.scalar(select(exists().where(*conditions))))

    def add(self, project: Project) -> None:
        self._session.add(project)

    def search(
        self, *, include_archived: bool, offset: int, limit: int
    ) -> tuple[list[Project], int]:
        conditions = [] if include_archived else [Project.archived_at.is_(None)]
        total = self._session.scalar(select(func.count()).select_from(Project).where(*conditions))
        projects = self._session.scalars(
            select(Project)
            .where(*conditions)
            .order_by(func.lower(Project.name))
            .offset(offset)
            .limit(limit)
        ).all()
        return list(projects), total or 0

    def member_counts(self, project_ids: Sequence[UUID]) -> dict[UUID, int]:
        if not project_ids:
            return {}
        rows = self._session.execute(
            select(ProjectMember.project_id, func.count())
            .where(ProjectMember.project_id.in_(project_ids))
            .group_by(ProjectMember.project_id)
        ).all()
        return {project_id: count for project_id, count in rows}

    def get_member(self, project_id: UUID, user_id: UUID) -> ProjectMember | None:
        return self._session.get(ProjectMember, (project_id, user_id))

    def add_member(self, project: Project, user: User) -> ProjectMember:
        member = ProjectMember(project=project, user=user)
        self._session.add(member)
        return member

    def remove_member(self, member: ProjectMember) -> None:
        self._session.delete(member)

    def remove_memberships_of(self, user_id: UUID) -> None:
        self._session.execute(
            delete(ProjectMember)
            .where(ProjectMember.user_id == user_id)
            .execution_options(synchronize_session="fetch")
        )

    def list_members(
        self, project_id: UUID, *, offset: int, limit: int
    ) -> tuple[list[ProjectMember], int]:
        condition = ProjectMember.project_id == project_id
        total = self._session.scalar(
            select(func.count()).select_from(ProjectMember).where(condition)
        )
        members = self._session.scalars(
            select(ProjectMember)
            .join(ProjectMember.user)
            .options(contains_eager(ProjectMember.user))
            .where(condition)
            .order_by(User.display_name, User.email)
            .offset(offset)
            .limit(limit)
        ).all()
        return list(members), total or 0

    def project_keys_led_by(self, user_id: UUID) -> list[str]:
        """Keys of every project the user leads, archived projects included."""
        keys = self._session.scalars(
            select(Project.key).where(Project.lead_id == user_id).order_by(Project.key)
        ).all()
        return list(keys)
