"""Close resolved tickets older than AUTO_CLOSE_AFTER_DAYS. Run with: python -m app.jobs.auto_close

Render runs it hourly (`raise-auto-close` in render.yaml). Overlapping runs are safe.
Logs only counts.
"""

from app.core.clock import Clock, utc_now
from app.core.config import get_settings
from app.core.constants import AUTO_CLOSE_BATCH_SIZE
from app.core.logging import configure_logging, get_logger
from app.db.database import Database
from app.services.auto_close_service import AutoCloseService

logger = get_logger("jobs.auto_close")


def run(
    database: Database, *, clock: Clock = utc_now, batch_size: int = AUTO_CLOSE_BATCH_SIZE
) -> int:
    """Closes every due ticket; returns how many this run closed."""
    with database.session() as session:
        closed = AutoCloseService(session, clock=clock).close_due_tickets(batch_size=batch_size)
    logger.info("Auto-close closed %d tickets", closed)
    return closed


def main() -> None:
    configure_logging()
    database = Database(get_settings().database_url)
    try:
        run(database)
    finally:
        database.dispose()


if __name__ == "__main__":
    main()
