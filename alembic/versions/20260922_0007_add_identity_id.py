"""add identity_id to users

Links a Raise user to their record in Optiminastic ID, the shared identity
service. The value is the `employee_id` claim from the OIDC token - deliberately
NOT the token's `sub`, which is a Keycloak implementation detail. Binding to
employee_id is what lets the identity provider be replaced later without
orphaning every foreign key in this database.

Nullable and additive on purpose:
  - Existing rows keep working untouched; nothing is rewritten.
  - `google_sub` is KEPT. It is both the rollback path to the old Google
    sign-in and the join key for the one-time backfill.
  - Users who have never signed in through Optiminastic ID simply have NULL
    here until they do.

Revision ID: 0007_add_identity_id
Revises: 0006_create_notifications
Create Date: 2026-09-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_add_identity_id"
down_revision: str | None = "0006_create_notifications"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen at write time. Later renames must not silently retarget this migration.
TABLE = "users"
COLUMN = "identity_id"
UNIQUE_CONSTRAINT = "uq_users_identity_id"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column(COLUMN, sa.Uuid(), nullable=True))
    # Unique rather than a plain index: two Raise users must never claim the same
    # identity. NULLs are exempt in Postgres, so unbound users are unaffected.
    op.create_unique_constraint(UNIQUE_CONSTRAINT, TABLE, [COLUMN])


def downgrade() -> None:
    op.drop_constraint(UNIQUE_CONSTRAINT, TABLE, type_="unique")
    op.drop_column(TABLE, COLUMN)
