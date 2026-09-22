from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import event
from sqlalchemy.orm import Session

SELECT_PREFIX = "SELECT"


@contextmanager
def recorded_selects(session: Session) -> Iterator[list[str]]:
    """Collects every SELECT sent on the session's connection inside the block."""
    statements: list[str] = []
    connection = session.connection()

    def record(_conn: object, _cursor: object, statement: str, *_args: object) -> None:
        if statement.lstrip().upper().startswith(SELECT_PREFIX):
            statements.append(statement)

    event.listen(connection, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(connection, "before_cursor_execute", record)
