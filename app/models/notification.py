import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, UUIDPrimaryKeyMixin
from app.db.types import TextEnum
from app.domain.enums import NotificationKind
from app.models.user import User


class Notification(UUIDPrimaryKeyMixin, Base):
    """An in-app notification. A null actor means the system; `read_at` is the only change.

    The kind CHECK constraint and the (recipient_id, read_at, created_at DESC) index are in
    migration 0006.
    """

    __tablename__ = "notifications"
    __mapper_args__ = {"eager_defaults": True}

    recipient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    ticket_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tickets.id"), nullable=False)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[NotificationKind] = mapped_column(TextEnum(NotificationKind), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # clock_timestamp() keeps notifications of one transaction in order (see OrderedTimestampMixin).
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=func.clock_timestamp(),
        server_default=func.now(),
    )

    actor: Mapped[User | None] = relationship(foreign_keys=[actor_id], lazy="joined")
