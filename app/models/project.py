import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.domain.tickets import FIRST_TICKET_NUMBER
from app.models.user import User


class Project(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "projects"

    key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    lead_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    next_ticket_number: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text(str(FIRST_TICKET_NUMBER))
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    lead: Mapped[User] = relationship(lazy="joined")


class ProjectMember(Base):
    """Membership row; created_at doubles as the date the user was added."""

    __tablename__ = "project_members"
    __mapper_args__ = {"eager_defaults": True}

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    project: Mapped[Project] = relationship()
    user: Mapped[User] = relationship(lazy="joined")
