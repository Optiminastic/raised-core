"""Logs keep ids, never search text or exception messages (spec: Logging).

Uvicorn's access log records the full request target, so `GET /api/users?q=jane.doe@...` from
the people picker would put an email address in the log. Unhandled errors are described by type
and stack frames only.
"""

import logging

from app.core.logging import configure_logging, describe_exception

ACCESS_LOGGER = "uvicorn.access"
ACCESS_LOG_FORMAT = '%s - "%s %s HTTP/%s" %d'
CLIENT_ADDRESS = "203.0.113.10:51234"
SEARCHED_EMAIL = "jane.doe%40optiminastic.com"
PERSONAL_DATA = "jane.doe@optiminastic.com"
OK_STATUS = 200


def access_record(target: str) -> logging.LogRecord:
    return logging.getLogger(ACCESS_LOGGER).makeRecord(
        ACCESS_LOGGER,
        logging.INFO,
        __file__,
        0,
        ACCESS_LOG_FORMAT,
        (CLIENT_ADDRESS, "GET", target, "1.1", OK_STATUS),
        None,
    )


def test_access_log_keeps_the_path_but_not_the_query_string() -> None:
    configure_logging()
    record = access_record(f"/api/users?q={SEARCHED_EMAIL}&status=active")

    assert logging.getLogger(ACCESS_LOGGER).filter(record)

    message = record.getMessage()
    assert "GET /api/users" in message
    assert "jane.doe" not in message
    assert len(record.args) == len((CLIENT_ADDRESS, "GET", "", "1.1", OK_STATUS))


def test_access_log_without_a_query_string_is_unchanged() -> None:
    configure_logging()
    record = access_record("/api/tickets/AVR-1")

    logging.getLogger(ACCESS_LOGGER).filter(record)

    assert record.getMessage() == f'{CLIENT_ADDRESS} - "GET /api/tickets/AVR-1 HTTP/1.1" 200'


def test_configuring_logging_twice_adds_the_access_filter_once() -> None:
    configure_logging()
    before = list(logging.getLogger(ACCESS_LOGGER).filters)

    configure_logging()

    assert logging.getLogger(ACCESS_LOGGER).filters == before


def _fail_with_personal_data() -> None:
    try:
        raise KeyError(PERSONAL_DATA)
    except KeyError as exc:
        raise ValueError(f"Could not load {PERSONAL_DATA}") from exc


def test_exception_descriptions_name_types_and_frames_without_messages() -> None:
    try:
        _fail_with_personal_data()
    except ValueError as exc:
        description = describe_exception(exc)

    assert "ValueError" in description
    assert "KeyError" in description
    assert "_fail_with_personal_data" in description
    assert PERSONAL_DATA not in description
