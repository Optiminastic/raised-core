import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, OrderedTimestampMixin, UUIDPrimaryKeyMixin
from app.models.ticket import Ticket
from app.models.user import User


class TicketComment(UUIDPrimaryKeyMixin, OrderedTimestampMixin, Base):
    """A markdown comment; `edited_at` marks edits and `deleted_at` hides it."""

    __tablename__ = "ticket_comments"

    ticket_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tickets.id"), nullable=False)
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    ticket: Mapped[Ticket] = relationship()
    author: Mapped[User] = relationship(lazy="joined", innerjoin=True)
