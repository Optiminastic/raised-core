import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, UUIDPrimaryKeyMixin
from app.db.types import TextEnum
from app.domain.enums import HistoryField
from app.models.user import User


class TicketHistory(UUIDPrimaryKeyMixin, Base):
    """Append-only field history. A null actor means the system made the change."""

    __tablename__ = "ticket_history"
    __mapper_args__ = {"eager_defaults": True}

    ticket_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tickets.id"), nullable=False)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    field: Mapped[HistoryField] = mapped_column(TextEnum(HistoryField), nullable=False)
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    # clock_timestamp() keeps entries of one transaction in order (see OrderedTimestampMixin).
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=func.clock_timestamp(),
        server_default=func.now(),
    )

    actor: Mapped[User | None] = relationship(lazy="joined")
