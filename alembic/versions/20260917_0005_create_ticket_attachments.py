"""create ticket attachments

Revision ID: 0005_create_ticket_attachments
Revises: 0004_create_tickets
Create Date: 2026-09-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_create_ticket_attachments"
down_revision: str | None = "0004_create_tickets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of app constants: migrations must not change when app code changes.
MIN_ATTACHMENT_BYTES = 1
MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
FILE_NAME_MAX_LENGTH = 150


def upgrade() -> None:
    op.create_table(
        "ticket_attachments",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("ticket_id", sa.Uuid(), sa.ForeignKey("tickets.id"), nullable=False),
        sa.Column("comment_id", sa.Uuid(), sa.ForeignKey("ticket_comments.id"), nullable=True),
        sa.Column("uploader_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("content_type", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            f"size_bytes BETWEEN {MIN_ATTACHMENT_BYTES} AND {MAX_ATTACHMENT_BYTES}",
            name=op.f("ck_ticket_attachments_size_bytes_range"),
        ),
        sa.CheckConstraint(
            f"char_length(file_name) BETWEEN 1 AND {FILE_NAME_MAX_LENGTH}",
            name=op.f("ck_ticket_attachments_file_name_length"),
        ),
        sa.UniqueConstraint("storage_key", name=op.f("uq_ticket_attachments_storage_key")),
    )
    op.create_index(
        "ix_ticket_attachments_ticket_id_created_at",
        "ticket_attachments",
        ["ticket_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_ticket_attachments_ticket_id_created_at", table_name="ticket_attachments")
    op.drop_table("ticket_attachments")
