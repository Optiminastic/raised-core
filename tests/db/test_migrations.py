from sqlalchemy import inspect, text

from app.core.config import Settings
from app.db.database import Database
from app.db.migrations import downgrade_database, upgrade_database

MIGRATED_TABLES = {
    "users",
    "projects",
    "project_members",
    "tickets",
    "ticket_comments",
    "ticket_watchers",
    "ticket_history",
    "ticket_attachments",
    "notifications",
}
USER_CHECK_CONSTRAINTS = {
    "ck_users_status",
    "ck_users_email_lowercase",
    "ck_users_display_name_length",
}
TRIGRAM_INDEXES = {"ix_tickets_title_trgm", "ix_tickets_description_trgm"}


def test_migrations_downgrade_to_base_and_upgrade_to_head(
    settings: Settings, migrated_database: Database
) -> None:
    downgrade_database(settings.database_url, "base")
    assert MIGRATED_TABLES.isdisjoint(inspect(migrated_database.engine).get_table_names())

    upgrade_database(settings.database_url, "head")
    assert MIGRATED_TABLES.issubset(inspect(migrated_database.engine).get_table_names())


def test_user_check_constraints_have_single_prefixed_names(migrated_database: Database) -> None:
    with migrated_database.engine.connect() as connection:
        names = set(
            connection.scalars(
                text(
                    "SELECT conname FROM pg_constraint "
                    "WHERE conrelid = 'users'::regclass AND contype = 'c'"
                )
            )
        )

    assert names == USER_CHECK_CONSTRAINTS


def test_ticket_search_uses_trigram_indexes(migrated_database: Database) -> None:
    with migrated_database.engine.connect() as connection:
        definitions = dict(
            connection.execute(
                text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'tickets'")
            ).all()
        )

    assert TRIGRAM_INDEXES.issubset(definitions)
    assert all("gin_trgm_ops" in definitions[name] for name in TRIGRAM_INDEXES)
