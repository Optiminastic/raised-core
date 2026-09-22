"""create tickets, ticket comments, ticket watchers, and ticket history

Revision ID: 0004_create_tickets
Revises: 0003_fix_user_constraint_names
Create Date: 2026-09-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_create_tickets"
down_revision: str | None = "0003_fix_user_constraint_names"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of app constants and enum values: migrations must not change when app code changes.
TICKET_TITLE_MAX_LENGTH = 255
TICKET_DESCRIPTION_MAX_LENGTH = 32_000
COMMENT_BODY_MAX_LENGTH = 16_000
FIRST_TICKET_NUMBER = 1
FIRST_TICKET_VERSION = 1
TICKET_TYPES = ("bug", "feature", "task", "question")
TICKET_PRIORITIES = ("low", "medium", "high", "urgent")
TICKET_STATUSES = ("open", "in_progress", "resolved", "reopened", "closed")
TICKET_RESOLUTIONS = ("fixed", "wont_fix", "duplicate", "cannot_reproduce", "done")
RESOLVED_STATUSES = ("resolved", "closed")
HISTORY_FIELDS = (
    "created",
    "status",
    "resolution",
    "assignee",
    "priority",
    "type",
    "title",
    "description",
    "attachment_added",
    "attachment_removed",
    "deleted",
)
DEFAULT_PRIORITY = "medium"
DEFAULT_STATUS = "open"


def _in_list(column: str, values: Sequence[str]) -> str:
    quoted = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({quoted})"


def upgrade() -> None:
    # Trusted extension (PostgreSQL 13+); powers ILIKE search on title and description.
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    _create_tickets()
    _create_ticket_comments()
    _create_ticket_watchers()
    _create_ticket_history()


def downgrade() -> None:
    # pg_trgm stays installed: this migration cannot tell whether it installed the extension,
    # and dropping it would break any other index or query in the database that relies on it.
    op.drop_index("ix_ticket_history_ticket_id_created_at", table_name="ticket_history")
    op.drop_table("ticket_history")
    op.drop_index("ix_ticket_watchers_user_id", table_name="ticket_watchers")
    op.drop_table("ticket_watchers")
    op.drop_index("ix_ticket_comments_ticket_id_created_at", table_name="ticket_comments")
    op.drop_table("ticket_comments")
    for index in (
        "ix_tickets_description_trgm",
        "ix_tickets_title_trgm",
        "ix_tickets_updated_at",
        "ix_tickets_status_resolved_at",
        "ix_tickets_reporter_id",
        "ix_tickets_assignee_id_status",
        "ix_tickets_project_id_status",
    ):
        op.drop_index(index, table_name="tickets")
    op.drop_table("tickets")


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    ]


def _create_tickets() -> None:
    # op.f() keeps full constraint names as written (see 0002).
    op.create_table(
        "tickets",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("priority", sa.Text(), nullable=False, server_default=DEFAULT_PRIORITY),
        sa.Column("status", sa.Text(), nullable=False, server_default=DEFAULT_STATUS),
        sa.Column("resolution", sa.Text(), nullable=True),
        sa.Column("reporter_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("assignee_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "version",
            sa.Integer(),
            nullable=False,
            server_default=sa.text(str(FIRST_TICKET_VERSION)),
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.UniqueConstraint("project_id", "number", name=op.f("uq_tickets_project_id_number")),
        sa.CheckConstraint(
            f"number >= {FIRST_TICKET_NUMBER}", name=op.f("ck_tickets_number_positive")
        ),
        sa.CheckConstraint(
            f"char_length(title) BETWEEN 1 AND {TICKET_TITLE_MAX_LENGTH}",
            name=op.f("ck_tickets_title_length"),
        ),
        sa.CheckConstraint(
            f"char_length(description) <= {TICKET_DESCRIPTION_MAX_LENGTH}",
            name=op.f("ck_tickets_description_length"),
        ),
        sa.CheckConstraint(_in_list("type", TICKET_TYPES), name=op.f("ck_tickets_type")),
        sa.CheckConstraint(
            _in_list("priority", TICKET_PRIORITIES), name=op.f("ck_tickets_priority")
        ),
        sa.CheckConstraint(_in_list("status", TICKET_STATUSES), name=op.f("ck_tickets_status")),
        sa.CheckConstraint(
            _in_list("resolution", TICKET_RESOLUTIONS), name=op.f("ck_tickets_resolution")
        ),
        sa.CheckConstraint(
            f"(resolution IS NOT NULL) = ({_in_list('status', RESOLVED_STATUSES)})",
            name=op.f("ck_tickets_resolution_matches_status"),
        ),
        sa.CheckConstraint(
            f"version >= {FIRST_TICKET_VERSION}", name=op.f("ck_tickets_version_positive")
        ),
    )
    op.create_index("ix_tickets_project_id_status", "tickets", ["project_id", "status"])
    op.create_index("ix_tickets_assignee_id_status", "tickets", ["assignee_id", "status"])
    op.create_index("ix_tickets_reporter_id", "tickets", ["reporter_id"])
    op.create_index("ix_tickets_status_resolved_at", "tickets", ["status", "resolved_at"])
    op.create_index("ix_tickets_updated_at", "tickets", [sa.text("updated_at DESC")])
    for column in ("title", "description"):
        op.create_index(
            f"ix_tickets_{column}_trgm",
            "tickets",
            [column],
            postgresql_using="gin",
            postgresql_ops={column: "gin_trgm_ops"},
        )


def _create_ticket_comments() -> None:
    op.create_table(
        "ticket_comments",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("ticket_id", sa.Uuid(), sa.ForeignKey("tickets.id"), nullable=False),
        sa.Column("author_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            f"char_length(body) BETWEEN 1 AND {COMMENT_BODY_MAX_LENGTH}",
            name=op.f("ck_ticket_comments_body_length"),
        ),
    )
    op.create_index(
        "ix_ticket_comments_ticket_id_created_at", "ticket_comments", ["ticket_id", "created_at"]
    )


def _create_ticket_watchers() -> None:
    op.create_table(
        "ticket_watchers",
        sa.Column("ticket_id", sa.Uuid(), sa.ForeignKey("tickets.id"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("ticket_id", "user_id", name=op.f("pk_ticket_watchers")),
    )
    op.create_index("ix_ticket_watchers_user_id", "ticket_watchers", ["user_id"])


def _create_ticket_history() -> None:
    op.create_table(
        "ticket_history",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("ticket_id", sa.Uuid(), sa.ForeignKey("tickets.id"), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("field", sa.Text(), nullable=False),
        sa.Column("old_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(_in_list("field", HISTORY_FIELDS), name=op.f("ck_ticket_history_field")),
    )
    op.create_index(
        "ix_ticket_history_ticket_id_created_at", "ticket_history", ["ticket_id", "created_at"]
    )
