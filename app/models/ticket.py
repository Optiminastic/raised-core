import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, OrderedTimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import TextEnum
from app.domain.enums import TicketPriority, TicketResolution, TicketStatus, TicketType
from app.domain.tickets import FIRST_TICKET_VERSION, format_ticket_key
from app.models.project import Project
from app.models.user import User


class Ticket(UUIDPrimaryKeyMixin, OrderedTimestampMixin, Base):
    """A ticket; `deleted_at` hides it everywhere. Project and people load with the ticket."""

    __tablename__ = "tickets"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    type: Mapped[TicketType] = mapped_column(TextEnum(TicketType), nullable=False)
    priority: Mapped[TicketPriority] = mapped_column(
        TextEnum(TicketPriority),
        nullable=False,
        default=TicketPriority.MEDIUM,
        server_default=TicketPriority.MEDIUM.value,
    )
    status: Mapped[TicketStatus] = mapped_column(
        TextEnum(TicketStatus),
        nullable=False,
        default=TicketStatus.OPEN,
        server_default=TicketStatus.OPEN.value,
    )
    resolution: Mapped[TicketResolution | None] = mapped_column(TextEnum(TicketResolution))
    reporter_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    assignee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=FIRST_TICKET_VERSION,
        server_default=text(str(FIRST_TICKET_VERSION)),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project: Mapped[Project] = relationship(lazy="joined", innerjoin=True)
    reporter: Mapped[User] = relationship(foreign_keys=[reporter_id], lazy="joined", innerjoin=True)
    assignee: Mapped[User] = relationship(foreign_keys=[assignee_id], lazy="joined", innerjoin=True)

    @property
    def key(self) -> str:
        return format_ticket_key(self.project.key, self.number)
