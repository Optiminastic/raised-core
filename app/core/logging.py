"""Log format and the rules that keep personal data out of logs.

Raise logs ids, never tokens, cookies, email addresses, ticket descriptions, or comment bodies.
Two places could break that rule without these helpers: uvicorn's access log, which records
query strings such as `?q=jane.doe@...`, and exception messages, which can quote SQL
parameters, PostgreSQL key values, or request data.
"""

import logging
import time
import traceback

LOG_FORMAT = "%(asctime)s.%(msecs)03dZ %(levelname)s %(name)s %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%dT%H:%M:%S"

UVICORN_ACCESS_LOGGER = "uvicorn.access"
# Uvicorn logs (client address, method, path with query string, HTTP version, status code).
ACCESS_LOG_ARGUMENT_COUNT = 5
ACCESS_LOG_TARGET_INDEX = 2
QUERY_SEPARATOR = "?"
REDACTED_QUERY = "?[redacted]"

CAUSE_SEPARATOR = "\nCaused by "
DATABASE_STATE_ATTRIBUTE = "sqlstate"
DATABASE_DIAGNOSTICS_ATTRIBUTE = "diag"
DATABASE_CONSTRAINT_ATTRIBUTE = "constraint_name"


class RedactQueryStringFilter(logging.Filter):
    """Keeps the path of an access log line and replaces its query string with a marker."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if not isinstance(args, tuple) or len(args) != ACCESS_LOG_ARGUMENT_COUNT:
            return True
        target = args[ACCESS_LOG_TARGET_INDEX]
        if isinstance(target, str) and QUERY_SEPARATOR in target:
            path = target.split(QUERY_SEPARATOR, 1)[0]
            redacted = list(args)
            redacted[ACCESS_LOG_TARGET_INDEX] = f"{path}{REDACTED_QUERY}"
            record.args = tuple(redacted)
        return True


def configure_logging(level: int = logging.INFO) -> None:
    """Log in UTC with one format. Leaves existing handlers (for example pytest's) alone."""
    logging.Formatter.converter = time.gmtime
    logging.basicConfig(level=level, format=LOG_FORMAT, datefmt=LOG_DATE_FORMAT)
    access_logger = logging.getLogger(UVICORN_ACCESS_LOGGER)
    if not any(isinstance(item, RedactQueryStringFilter) for item in access_logger.filters):
        access_logger.addFilter(RedactQueryStringFilter())


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"raise.{name}")


def describe_exception(exc: BaseException) -> str:
    """Exception types, database error codes, and stack frames, without any message text."""
    sections = []
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        frames = "".join(traceback.format_tb(current.__traceback__))
        sections.append(f"{_exception_label(current)}\n{frames}".rstrip())
        current = _cause_of(current)
    return CAUSE_SEPARATOR.join(sections)


def _exception_label(exc: BaseException) -> str:
    exception_type = type(exc)
    label = f"{exception_type.__module__}.{exception_type.__qualname__}"
    details = _database_details(exc)
    return f"{label} ({details})" if details else label


def _database_details(exc: BaseException) -> str:
    """The SQLSTATE and constraint name of a database driver error: schema facts, not data."""
    state = getattr(exc, DATABASE_STATE_ATTRIBUTE, None)
    diagnostics = getattr(exc, DATABASE_DIAGNOSTICS_ATTRIBUTE, None)
    constraint = getattr(diagnostics, DATABASE_CONSTRAINT_ATTRIBUTE, None)
    details = [f"sqlstate {state}" if state else "", f"constraint {constraint}" if constraint else ""]
    return ", ".join(detail for detail in details if detail)


def _cause_of(exc: BaseException) -> BaseException | None:
    if exc.__cause__ is not None:
        return exc.__cause__
    return None if exc.__suppress_context__ else exc.__context__
