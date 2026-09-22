from uuid import UUID, uuid4

import pytest

from app.core.errors import TicketConflictError, ValidationError
from app.domain.enums import HistoryField, TicketPriority, TicketStatus, TicketType, UserStatus
from app.domain.tickets import (
    PRIORITY_SORT_ORDER,
    STATUS_SORT_ORDER,
    UNRESOLVED_STATUSES,
    FieldChange,
    TicketEdits,
    TicketFields,
    TicketRole,
    apply_edits,
    build_search,
    edit_changes,
    ensure_current_version,
    format_ticket_key,
    history_value,
    normalize_comment_body,
    normalize_ticket_description,
    parse_ticket_key,
    resolve_person_filter,
    ticket_access,
)

REPORTER_ID = uuid4()
ASSIGNEE_ID = uuid4()
LEAD_ID = uuid4()
OTHER_ID = uuid4()
VIEWER_ID = uuid4()

CURRENT_FIELDS = TicketFields(
    title="Payment page crashes",
    description="Steps",
    type=TicketType.BUG,
    priority=TicketPriority.MEDIUM,
)


@pytest.mark.parametrize(
    ("project_key", "number", "expected"),
    [("AVR", 42, "AVR-42"), ("PO2", 1, "PO2-1"), ("ABCDEFGHIJ", 1000, "ABCDEFGHIJ-1000")],
)
def test_format_ticket_key(project_key: str, number: int, expected: str) -> None:
    assert format_ticket_key(project_key, number) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("AVR-42", ("AVR", 42)),
        ("avr-42", ("AVR", 42)),
        ("Po2-7", ("PO2", 7)),
        ("ABCDEFGHIJ-1", ("ABCDEFGHIJ", 1)),
        ("AVR-007", ("AVR", 7)),
        ("AVR-2147483647", ("AVR", 2147483647)),
        ("AVR-2147483648", None),
        ("AVR-0", None),
        ("A-1", None),
        ("ABCDEFGHIJK-1", None),
        ("1AB-1", None),
        ("AVR-", None),
        ("AVR42", None),
        ("AVR-4a", None),
        ("AVR--1", None),
        ("AV_R-1", None),
        (" AVR-1", None),
        ("AVR-1\n", None),
        ("AVR-١", None),
        ("", None),
    ],
)
def test_parse_ticket_key(value: str, expected: tuple[str, int] | None) -> None:
    assert parse_ticket_key(value) == expected


def test_unresolved_statuses_are_open_in_progress_and_reopened() -> None:
    assert (
        frozenset({TicketStatus.OPEN, TicketStatus.IN_PROGRESS, TicketStatus.REOPENED})
        == UNRESOLVED_STATUSES
    )


def test_sort_orders_match_the_contract() -> None:
    assert PRIORITY_SORT_ORDER == (
        TicketPriority.URGENT,
        TicketPriority.HIGH,
        TicketPriority.MEDIUM,
        TicketPriority.LOW,
    )
    assert STATUS_SORT_ORDER == (
        TicketStatus.OPEN,
        TicketStatus.REOPENED,
        TicketStatus.IN_PROGRESS,
        TicketStatus.RESOLVED,
        TicketStatus.CLOSED,
    )


def access_for(actor_id: UUID, *, is_tech_lead: bool = False, archived: bool = False):
    return ticket_access(
        actor_id=actor_id,
        actor_is_tech_lead=is_tech_lead,
        actor_status=UserStatus.ACTIVE,
        reporter_id=REPORTER_ID,
        assignee_id=ASSIGNEE_ID,
        project_lead_id=LEAD_ID,
        project_archived=archived,
    )


@pytest.mark.parametrize(
    ("actor_id", "is_tech_lead", "expected"),
    [
        (REPORTER_ID, False, {TicketRole.REPORTER}),
        (ASSIGNEE_ID, False, {TicketRole.ASSIGNEE}),
        (LEAD_ID, False, {TicketRole.PROJECT_LEAD}),
        (OTHER_ID, True, {TicketRole.TECH_LEAD}),
        (OTHER_ID, False, set()),
        (LEAD_ID, True, {TicketRole.PROJECT_LEAD, TicketRole.TECH_LEAD}),
    ],
)
def test_ticket_access_collects_every_role(
    actor_id: UUID, is_tech_lead: bool, expected: set[TicketRole]
) -> None:
    assert access_for(actor_id, is_tech_lead=is_tech_lead).roles == expected


def test_one_person_can_hold_several_roles() -> None:
    same_id = uuid4()

    access = ticket_access(
        actor_id=same_id,
        actor_is_tech_lead=False,
        actor_status=UserStatus.ACTIVE,
        reporter_id=same_id,
        assignee_id=same_id,
        project_lead_id=same_id,
        project_archived=False,
    )

    assert access.roles == {TicketRole.REPORTER, TicketRole.ASSIGNEE, TicketRole.PROJECT_LEAD}


@pytest.mark.parametrize(
    ("status", "expected"),
    [(UserStatus.ACTIVE, True), (UserStatus.INVITED, False), (UserStatus.DEACTIVATED, False)],
)
def test_ticket_access_records_whether_the_actor_is_active(
    status: UserStatus, expected: bool
) -> None:
    access = ticket_access(
        actor_id=ASSIGNEE_ID,
        actor_is_tech_lead=False,
        actor_status=status,
        reporter_id=REPORTER_ID,
        assignee_id=ASSIGNEE_ID,
        project_lead_id=LEAD_ID,
        project_archived=True,
    )

    assert access.actor_active is expected
    assert access.project_archived is True


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", ""),
        ("   \n\t", ""),
        ("Steps\n\n", "Steps"),
        ("    indented code\n", "    indented code"),
    ],
)
def test_normalize_ticket_description(value: str, expected: str) -> None:
    assert normalize_ticket_description(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, None), ("", None), ("  \n ", None), ("  Fixed it. \n", "Fixed it.")],
)
def test_normalize_comment_body(value: str | None, expected: str | None) -> None:
    assert normalize_comment_body(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (TicketStatus.IN_PROGRESS, "in_progress"),
        (UUID("0b8d6d8e-3f6a-4d1e-9d35-5a1c2f9f7a10"), "0b8d6d8e-3f6a-4d1e-9d35-5a1c2f9f7a10"),
        ("Title", "Title"),
    ],
)
def test_history_value(value: object, expected: str | None) -> None:
    assert history_value(value) == expected  # type: ignore[arg-type]


def test_apply_edits_keeps_fields_that_were_not_sent() -> None:
    edits = TicketEdits(title="New title", priority=TicketPriority.URGENT)

    assert apply_edits(CURRENT_FIELDS, edits) == TicketFields(
        title="New title",
        description="Steps",
        type=TicketType.BUG,
        priority=TicketPriority.URGENT,
    )


def test_edit_changes_list_only_fields_that_differ_in_a_fixed_order() -> None:
    after = apply_edits(
        CURRENT_FIELDS,
        TicketEdits(
            title="Payment page crashes",
            description="More steps",
            type=TicketType.TASK,
            priority=TicketPriority.HIGH,
        ),
    )

    assert edit_changes(CURRENT_FIELDS, after) == [
        FieldChange(HistoryField.DESCRIPTION, "Steps", "More steps"),
        FieldChange(HistoryField.TYPE, "bug", "task"),
        FieldChange(HistoryField.PRIORITY, "medium", "high"),
    ]


def test_edit_changes_are_empty_when_nothing_changes() -> None:
    assert edit_changes(CURRENT_FIELDS, CURRENT_FIELDS) == []


@pytest.mark.parametrize(
    ("edits", "expected"),
    [
        (TicketEdits(title="x"), [HistoryField.TITLE]),
        (TicketEdits(description=""), [HistoryField.DESCRIPTION]),
        (
            TicketEdits(type=TicketType.TASK, priority=TicketPriority.LOW),
            [HistoryField.TYPE, HistoryField.PRIORITY],
        ),
        (TicketEdits(), []),
    ],
)
def test_ticket_edits_report_the_fields_that_were_sent(
    edits: TicketEdits, expected: list[HistoryField]
) -> None:
    assert edits.provided_fields() == expected


def test_matching_version_passes() -> None:
    ensure_current_version(current=4, expected=4)


@pytest.mark.parametrize("expected", [3, 5])
def test_stale_or_future_version_is_a_conflict(expected: int) -> None:
    with pytest.raises(TicketConflictError) as exc_info:
        ensure_current_version(current=4, expected=expected)

    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "ticket_conflict"
    assert exc_info.value.detail == (
        "This ticket was changed by someone else. Refresh and try again."
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("me", VIEWER_ID),
        (" ME ", VIEWER_ID),
        (str(OTHER_ID), OTHER_ID),
        (str(OTHER_ID).upper(), OTHER_ID),
    ],
)
def test_resolve_person_filter(value: str | None, expected: UUID | None) -> None:
    assert resolve_person_filter(value, viewer_id=VIEWER_ID, field="assignee") == expected


@pytest.mark.parametrize("value", ["", "you", "12345", "me, you"])
def test_resolve_person_filter_rejects_anything_else(value: str) -> None:
    with pytest.raises(ValidationError) as exc_info:
        resolve_person_filter(value, viewer_id=VIEWER_ID, field="reporter")

    assert [item.field for item in exc_info.value.fields or []] == ["reporter"]


@pytest.mark.parametrize("query", [None, "", "   "])
def test_build_search_ignores_blank_queries(query: str | None) -> None:
    assert build_search(query) is None


def test_build_search_uses_the_trimmed_text() -> None:
    search = build_search("  checkout crash ")

    assert search is not None
    assert search.text == "checkout crash"
    assert search.key is None


def test_build_search_recognizes_a_ticket_key() -> None:
    search = build_search(" avr-42 ")

    assert search is not None
    assert search.text == "avr-42"
    assert search.key == ("AVR", 42)
