"""fix user constraint names

Migration 0001 passed plain names to CHECK constraints, so the metadata naming convention
prefixed them a second time (ck_users_ck_users_status). This renames them to the intended names.
Unique constraints and indexes were not affected.

Revision ID: 0003_fix_user_constraint_names
Revises: 0002_create_projects
Create Date: 2026-09-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_fix_user_constraint_names"
down_revision: str | None = "0002_create_projects"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Doubled name produced by 0001 -> intended name.
RENAMES = {
    "ck_users_ck_users_status": "ck_users_status",
    "ck_users_ck_users_email_lowercase": "ck_users_email_lowercase",
    "ck_users_ck_users_display_name_length": "ck_users_display_name_length",
}


def upgrade() -> None:
    for doubled, intended in RENAMES.items():
        op.execute(f"ALTER TABLE users RENAME CONSTRAINT {doubled} TO {intended}")


def downgrade() -> None:
    for doubled, intended in RENAMES.items():
        op.execute(f"ALTER TABLE users RENAME CONSTRAINT {intended} TO {doubled}")
