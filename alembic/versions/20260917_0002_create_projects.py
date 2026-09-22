"""create projects and project members

Revision ID: 0002_create_projects
Revises: 0001_create_users
Create Date: 2026-09-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_create_projects"
down_revision: str | None = "0001_create_users"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of app constants: migrations must not change when app code changes.
PROJECT_NAME_MAX_LENGTH = 100
PROJECT_DESCRIPTION_MAX_LENGTH = 2000
FIRST_TICKET_NUMBER = 1


def upgrade() -> None:
    _create_projects()
    _create_project_members()


def downgrade() -> None:
    op.drop_index("ix_project_members_user_id", table_name="project_members")
    op.drop_table("project_members")
    op.drop_index("ix_projects_lead_id", table_name="projects")
    op.drop_index("uq_projects_name_lower", table_name="projects")
    op.drop_table("projects")


def _create_projects() -> None:
    # op.f() keeps full constraint names as written; otherwise the metadata naming
    # convention prefixes them a second time (ck_projects_ck_projects_...).
    op.create_table(
        "projects",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("lead_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "next_ticket_number",
            sa.Integer(),
            nullable=False,
            server_default=sa.text(str(FIRST_TICKET_NUMBER)),
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("key", name="uq_projects_key"),
        sa.CheckConstraint("key ~ '^[A-Z][A-Z0-9]{1,9}$'", name=op.f("ck_projects_key_format")),
        sa.CheckConstraint(
            f"char_length(name) BETWEEN 1 AND {PROJECT_NAME_MAX_LENGTH}",
            name=op.f("ck_projects_name_length"),
        ),
        sa.CheckConstraint(
            f"char_length(description) <= {PROJECT_DESCRIPTION_MAX_LENGTH}",
            name=op.f("ck_projects_description_length"),
        ),
        sa.CheckConstraint(
            f"next_ticket_number >= {FIRST_TICKET_NUMBER}",
            name=op.f("ck_projects_next_ticket_number_positive"),
        ),
    )
    op.create_index("uq_projects_name_lower", "projects", [sa.text("lower(name)")], unique=True)
    op.create_index("ix_projects_lead_id", "projects", ["lead_id"])


def _create_project_members() -> None:
    op.create_table(
        "project_members",
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("project_id", "user_id", name="pk_project_members"),
    )
    op.create_index("ix_project_members_user_id", "project_members", ["user_id"])
