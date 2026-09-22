import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, OrderedTimestampMixin, UUIDPrimaryKeyMixin
from app.models.ticket import Ticket
from app.models.user import User


class TicketAttachment(UUIDPrimaryKeyMixin, OrderedTimestampMixin, Base):
    """A file on a ticket, optionally added with a comment; `deleted_at` hides it.

    The object lives in private storage under `storage_key`. Size and name limits are CHECK
    constraints in migration 0005.
    """

    __tablename__ = "ticket_attachments"

    ticket_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tickets.id"), nullable=False)
    comment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ticket_comments.id"))
    uploader_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    file_name: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    ticket: Mapped[Ticket] = relationship()
    uploader: Mapped[User] = relationship(lazy="joined", innerjoin=True)
