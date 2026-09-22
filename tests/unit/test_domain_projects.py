from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.core.constants import PROJECT_KEY_MAX_LENGTH
from app.core.errors import (
    CannotRemoveProjectLeadError,
    ProjectArchivedError,
    UserIsProjectLeadError,
)
from app.domain.enums import UserStatus
from app.domain.projects import (
    can_edit_project,
    can_join_project,
    can_manage_members,
    ensure_member_removable,
    ensure_not_leading_projects,
    ensure_project_active,
    is_valid_project_key,
    next_archived_at,
    normalize_description,
    normalize_project_key,
)

ARCHIVED_AT = datetime(2026, 9, 1, 8, 0, tzinfo=UTC)
NOW = datetime(2026, 9, 17, 9, 30, tzinfo=UTC)


def test_normalize_project_key_trims_and_uppercases() -> None:
    assert normalize_project_key("  avr2 ") == "AVR2"


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("AVR", True),
        ("PO2", True),
        ("ABCDEFGHIJ", True),
        ("A", False),
        ("ABCDEFGHIJK", False),
        ("1AB", False),
        ("AB-C", False),
        ("avr", False),
        ("AVR\n", False),
        ("", False),
    ],
)
def test_is_valid_project_key(key: str, expected: bool) -> None:
    assert is_valid_project_key(key) is expected


def test_key_length_limit_matches_the_constant() -> None:
    assert is_valid_project_key("A" * PROJECT_KEY_MAX_LENGTH) is True
    assert is_valid_project_key("A" * (PROJECT_KEY_MAX_LENGTH + 1)) is False


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        (None, None),
        ("", None),
        ("   \n ", None),
        ("  Payments app \n", "Payments app"),
    ],
)
def test_normalize_description(description: str | None, expected: str | None) -> None:
    assert normalize_description(description) == expected


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (UserStatus.ACTIVE, True),
        (UserStatus.INVITED, True),
        (UserStatus.DEACTIVATED, False),
    ],
)
def test_can_join_project(status: UserStatus, expected: bool) -> None:
    assert can_join_project(status) is expected


@pytest.mark.parametrize(("actor_is_tech_lead", "expected"), [(True, True), (False, False)])
def test_only_the_tech_lead_can_edit_a_project(actor_is_tech_lead: bool, expected: bool) -> None:
    assert can_edit_project(actor_is_tech_lead=actor_is_tech_lead) is expected


def test_the_project_lead_can_manage_members() -> None:
    lead_id = uuid4()

    assert can_manage_members(actor_id=lead_id, actor_is_tech_lead=False, lead_id=lead_id) is True


def test_the_tech_lead_can_manage_members_of_any_project() -> None:
    assert can_manage_members(actor_id=uuid4(), actor_is_tech_lead=True, lead_id=uuid4()) is True


def test_other_staff_cannot_manage_members() -> None:
    assert can_manage_members(actor_id=uuid4(), actor_is_tech_lead=False, lead_id=uuid4()) is False


def test_active_project_passes_the_archive_check() -> None:
    ensure_project_active(None)


def test_archived_project_is_rejected() -> None:
    with pytest.raises(ProjectArchivedError):
        ensure_project_active(ARCHIVED_AT)


def test_regular_member_is_removable() -> None:
    ensure_member_removable(user_id=uuid4(), lead_id=uuid4())


def test_project_lead_is_not_removable() -> None:
    lead_id = uuid4()

    with pytest.raises(CannotRemoveProjectLeadError):
        ensure_member_removable(user_id=lead_id, lead_id=lead_id)


def test_user_leading_no_projects_passes() -> None:
    ensure_not_leading_projects(display_name="Dev", led_project_keys=[])


def test_user_leading_projects_is_rejected_with_the_project_keys() -> None:
    with pytest.raises(UserIsProjectLeadError) as exc_info:
        ensure_not_leading_projects(display_name="Avora Lead", led_project_keys=["AVR", "TNS"])

    assert exc_info.value.detail == "Avora Lead leads AVR, TNS. Choose a new lead first."


@pytest.mark.parametrize(
    ("current", "archive", "expected"),
    [
        (None, True, NOW),
        (ARCHIVED_AT, True, ARCHIVED_AT),
        (ARCHIVED_AT, False, None),
        (None, False, None),
    ],
)
def test_next_archived_at(
    current: datetime | None, archive: bool, expected: datetime | None
) -> None:
    assert next_archived_at(current=current, archive=archive, now=NOW) == expected
