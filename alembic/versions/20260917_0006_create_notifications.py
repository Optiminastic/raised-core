"""create notifications

Revision ID: 0006_create_notifications
Revises: 0005_create_ticket_attachments
Create Date: 2026-09-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_create_notifications"
down_revision: str | None = "0005_create_ticket_attachments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copy of the notification kinds: migrations must not change when app code changes.
NOTIFICATION_KINDS = (
    "assigned",
    "mentioned",
    "commented",
    "status_changed",
    "resolved",
    "reopened",
    "closed",
    "auto_closed",
)


def _in_list(column: str, values: Sequence[str]) -> str:
    quoted = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({quoted})"


def upgrade() -> None:
    # Append-only apart from read_at, so there is no updated_at.
    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("recipient_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("ticket_id", sa.Uuid(), sa.ForeignKey("tickets.id"), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            _in_list("kind", NOTIFICATION_KINDS), name=op.f("ck_notifications_kind")
        ),
    )
    # Serves the unread count and the newest-first list for one recipient.
    op.create_index(
        "ix_notifications_recipient_id_read_at_created_at",
        "notifications",
        ["recipient_id", "read_at", sa.text("created_at DESC")],
    )


def downgrade() -> None:
    op.drop_index("ix_notifications_recipient_id_read_at_created_at", table_name="notifications")
    op.drop_table("notifications")
