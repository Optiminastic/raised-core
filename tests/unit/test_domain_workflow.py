"""Every status and action pair of the Jira classic workflow, table-driven."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from app.core.errors import (
    ForbiddenError,
    InvalidTransitionError,
    ProjectArchivedError,
    ValidationError,
)
from app.domain.enums import HistoryField, TicketAction, TicketResolution, TicketStatus
from app.domain.tickets import FieldChange, TicketAccess, TicketRole
from app.domain.workflow import (
    WorkflowState,
    allowed_transitions,
    apply_transition,
    find_rule,
    require_transition,
    workflow_changes,
)

NOW = datetime(2026, 9, 17, 9, 30, tzinfo=UTC)
RESOLVED_AT = datetime(2026, 9, 15, 8, 0, tzinfo=UTC)
CLOSED_AT = datetime(2026, 9, 16, 8, 0, tzinfo=UTC)

A = TicketAction
S = TicketStatus
R = TicketRole

WORKERS = frozenset({R.ASSIGNEE, R.PROJECT_LEAD, R.TECH_LEAD})
CONFIRMERS = frozenset({R.REPORTER, R.PROJECT_LEAD, R.TECH_LEAD})
LEADS = frozenset({R.PROJECT_LEAD, R.TECH_LEAD})

# (from status, action) -> (target status, roles allowed). Pairs not listed are invalid.
WORKFLOW = {
    (S.OPEN, A.START_PROGRESS): (S.IN_PROGRESS, WORKERS),
    (S.REOPENED, A.START_PROGRESS): (S.IN_PROGRESS, WORKERS),
    (S.IN_PROGRESS, A.STOP_PROGRESS): (S.OPEN, WORKERS),
    (S.OPEN, A.RESOLVE): (S.RESOLVED, WORKERS),
    (S.IN_PROGRESS, A.RESOLVE): (S.RESOLVED, WORKERS),
    (S.REOPENED, A.RESOLVE): (S.RESOLVED, WORKERS),
    (S.RESOLVED, A.CLOSE): (S.CLOSED, CONFIRMERS | {R.SYSTEM}),
    (S.OPEN, A.CLOSE): (S.CLOSED, LEADS),
    (S.IN_PROGRESS, A.CLOSE): (S.CLOSED, LEADS),
    (S.REOPENED, A.CLOSE): (S.CLOSED, LEADS),
    (S.RESOLVED, A.REOPEN): (S.REOPENED, CONFIRMERS),
    (S.CLOSED, A.REOPEN): (S.REOPENED, CONFIRMERS),
}
ALL_PAIRS = [(status, action) for status in TicketStatus for action in TicketAction]
VALID_PAIRS = list(WORKFLOW)
INVALID_PAIRS = [pair for pair in ALL_PAIRS if pair not in WORKFLOW]


def access(*roles: TicketRole, active: bool = True, archived: bool = False) -> TicketAccess:
    return TicketAccess(roles=frozenset(roles), actor_active=active, project_archived=archived)


def state(status: TicketStatus) -> WorkflowState:
    if status == S.RESOLVED:
        return WorkflowState(status, TicketResolution.FIXED, RESOLVED_AT, None)
    if status == S.CLOSED:
        return WorkflowState(status, TicketResolution.FIXED, RESOLVED_AT, CLOSED_AT)
    return WorkflowState(status, None, None, None)


def valid_inputs(status: TicketStatus, action: TicketAction) -> dict[str, object]:
    """The smallest input each valid pair accepts."""
    rule = find_rule(action, status)
    assert rule is not None
    return {
        "resolution": TicketResolution.DONE if rule.requires_resolution else None,
        "comment": "Still broken on Safari." if rule.requires_comment else None,
    }


@pytest.mark.parametrize(("status", "action"), ALL_PAIRS)
def test_every_status_and_action_pair(status: TicketStatus, action: TicketAction) -> None:
    rule = find_rule(action, status)

    expected = WORKFLOW.get((status, action))
    assert (rule.to_status if rule else None) == (expected[0] if expected else None)


@pytest.mark.parametrize(("status", "action"), VALID_PAIRS)
@pytest.mark.parametrize("role", list(TicketRole))
def test_each_valid_pair_is_allowed_only_for_its_roles(
    status: TicketStatus, action: TicketAction, role: TicketRole
) -> None:
    allowed_roles = WORKFLOW[(status, action)][1]

    if role in allowed_roles:
        assert (
            require_transition(access(role), action, status).to_status
            == WORKFLOW[(status, action)][0]
        )
    else:
        with pytest.raises(ForbiddenError):
            require_transition(access(role), action, status)


@pytest.mark.parametrize(("status", "action"), INVALID_PAIRS)
def test_invalid_pairs_are_rejected_even_for_the_tech_lead(
    status: TicketStatus, action: TicketAction
) -> None:
    with pytest.raises(InvalidTransitionError) as exc_info:
        require_transition(access(R.TECH_LEAD, R.PROJECT_LEAD), action, status)

    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "invalid_transition"


@pytest.mark.parametrize(("status", "action"), VALID_PAIRS)
def test_archived_projects_reject_every_transition(
    status: TicketStatus, action: TicketAction
) -> None:
    with pytest.raises(ProjectArchivedError):
        require_transition(access(R.TECH_LEAD, archived=True), action, status)


def test_forbidden_is_reported_before_archived() -> None:
    with pytest.raises(ForbiddenError):
        require_transition(access(R.REPORTER, archived=True), A.RESOLVE, S.OPEN)


def test_deactivated_actors_cannot_transition() -> None:
    with pytest.raises(ForbiddenError):
        require_transition(access(R.TECH_LEAD, active=False), A.START_PROGRESS, S.OPEN)


@pytest.mark.parametrize(
    ("roles", "status", "expected"),
    [
        ({R.ASSIGNEE}, S.OPEN, [A.START_PROGRESS, A.RESOLVE]),
        ({R.ASSIGNEE}, S.IN_PROGRESS, [A.STOP_PROGRESS, A.RESOLVE]),
        ({R.ASSIGNEE}, S.REOPENED, [A.START_PROGRESS, A.RESOLVE]),
        ({R.ASSIGNEE}, S.RESOLVED, []),
        ({R.ASSIGNEE}, S.CLOSED, []),
        ({R.REPORTER}, S.OPEN, []),
        ({R.REPORTER}, S.RESOLVED, [A.CLOSE, A.REOPEN]),
        ({R.REPORTER}, S.CLOSED, [A.REOPEN]),
        ({R.PROJECT_LEAD}, S.OPEN, [A.START_PROGRESS, A.RESOLVE, A.CLOSE]),
        ({R.PROJECT_LEAD}, S.IN_PROGRESS, [A.STOP_PROGRESS, A.RESOLVE, A.CLOSE]),
        ({R.TECH_LEAD}, S.RESOLVED, [A.CLOSE, A.REOPEN]),
        ({R.TECH_LEAD}, S.CLOSED, [A.REOPEN]),
        (set(), S.OPEN, []),
        (set(), S.RESOLVED, []),
    ],
)
def test_allowed_transitions(
    roles: set[TicketRole], status: TicketStatus, expected: list[TicketAction]
) -> None:
    assert allowed_transitions(access(*roles), status) == tuple(expected)


@pytest.mark.parametrize("status", list(TicketStatus))
def test_allowed_transitions_are_empty_for_archived_projects_and_deactivated_actors(
    status: TicketStatus,
) -> None:
    everyone = list(TicketRole)

    assert allowed_transitions(access(*everyone, archived=True), status) == ()
    assert allowed_transitions(access(*everyone, active=False), status) == ()


@pytest.mark.parametrize(("status", "action"), VALID_PAIRS)
def test_every_valid_pair_moves_to_its_target(status: TicketStatus, action: TicketAction) -> None:
    rule = require_transition(access(R.TECH_LEAD), action, status)

    result = apply_transition(rule, state(status), now=NOW, **valid_inputs(status, action))

    assert result.state.status == WORKFLOW[(status, action)][0]


@pytest.mark.parametrize("action", [A.START_PROGRESS, A.STOP_PROGRESS])
def test_progress_actions_change_only_the_status(action: TicketAction) -> None:
    status = S.OPEN if action == A.START_PROGRESS else S.IN_PROGRESS
    rule = require_transition(access(R.ASSIGNEE), action, status)

    result = apply_transition(rule, state(status), resolution=None, comment=None, now=NOW)

    assert result.state == replace(state(status), status=rule.to_status)
    assert result.comment is None


@pytest.mark.parametrize("status", [S.OPEN, S.IN_PROGRESS, S.REOPENED])
def test_resolve_sets_the_resolution_and_resolved_at(status: TicketStatus) -> None:
    rule = require_transition(access(R.ASSIGNEE), A.RESOLVE, status)

    result = apply_transition(
        rule, state(status), resolution=TicketResolution.FIXED, comment="  Fixed. ", now=NOW
    )

    assert result.state == WorkflowState(S.RESOLVED, TicketResolution.FIXED, NOW, None)
    assert result.comment == "Fixed."


def test_close_from_resolved_keeps_the_resolution_and_sets_closed_at() -> None:
    rule = require_transition(access(R.REPORTER), A.CLOSE, S.RESOLVED)

    result = apply_transition(rule, state(S.RESOLVED), resolution=None, comment=None, now=NOW)

    assert result.state == WorkflowState(S.CLOSED, TicketResolution.FIXED, RESOLVED_AT, NOW)


@pytest.mark.parametrize("status", [S.OPEN, S.IN_PROGRESS, S.REOPENED])
def test_close_from_an_unresolved_status_sets_resolution_and_closed_at(
    status: TicketStatus,
) -> None:
    rule = require_transition(access(R.PROJECT_LEAD), A.CLOSE, status)

    result = apply_transition(
        rule, state(status), resolution=TicketResolution.WONT_FIX, comment=None, now=NOW
    )

    assert result.state == WorkflowState(S.CLOSED, TicketResolution.WONT_FIX, None, NOW)


@pytest.mark.parametrize("status", [S.RESOLVED, S.CLOSED])
def test_reopen_clears_resolution_and_dates_and_keeps_the_comment(status: TicketStatus) -> None:
    rule = require_transition(access(R.REPORTER), A.REOPEN, status)

    result = apply_transition(
        rule, state(status), resolution=None, comment=" Still broken. ", now=NOW
    )

    assert result.state == WorkflowState(S.REOPENED, None, None, None)
    assert result.comment == "Still broken."


@pytest.mark.parametrize(
    ("status", "action"),
    [(S.OPEN, A.RESOLVE), (S.IN_PROGRESS, A.RESOLVE), (S.OPEN, A.CLOSE), (S.REOPENED, A.CLOSE)],
)
def test_resolution_is_required_to_resolve_or_close_an_unresolved_ticket(
    status: TicketStatus, action: TicketAction
) -> None:
    rule = require_transition(access(R.TECH_LEAD), action, status)

    with pytest.raises(ValidationError) as exc_info:
        apply_transition(rule, state(status), resolution=None, comment=None, now=NOW)

    assert [item.field for item in exc_info.value.fields or []] == ["resolution"]


@pytest.mark.parametrize(
    ("status", "action"),
    [
        (S.OPEN, A.START_PROGRESS),
        (S.IN_PROGRESS, A.STOP_PROGRESS),
        (S.RESOLVED, A.CLOSE),
        (S.CLOSED, A.REOPEN),
    ],
)
def test_resolution_is_rejected_where_it_is_not_used(
    status: TicketStatus, action: TicketAction
) -> None:
    rule = require_transition(access(R.TECH_LEAD), action, status)
    inputs = valid_inputs(status, action) | {"resolution": TicketResolution.DONE}

    with pytest.raises(ValidationError) as exc_info:
        apply_transition(rule, state(status), now=NOW, **inputs)

    assert [item.field for item in exc_info.value.fields or []] == ["resolution"]


@pytest.mark.parametrize("comment", [None, "", "   \n"])
@pytest.mark.parametrize("status", [S.RESOLVED, S.CLOSED])
def test_reopen_requires_a_non_blank_comment(status: TicketStatus, comment: str | None) -> None:
    rule = require_transition(access(R.REPORTER), A.REOPEN, status)

    with pytest.raises(ValidationError) as exc_info:
        apply_transition(rule, state(status), resolution=None, comment=comment, now=NOW)

    assert [item.field for item in exc_info.value.fields or []] == ["comment"]


@pytest.mark.parametrize(
    ("status", "action"), [(S.OPEN, A.START_PROGRESS), (S.IN_PROGRESS, A.STOP_PROGRESS)]
)
def test_progress_actions_reject_a_comment(status: TicketStatus, action: TicketAction) -> None:
    rule = require_transition(access(R.ASSIGNEE), action, status)

    with pytest.raises(ValidationError) as exc_info:
        apply_transition(rule, state(status), resolution=None, comment="Working on it", now=NOW)

    assert [item.field for item in exc_info.value.fields or []] == ["comment"]


@pytest.mark.parametrize(
    ("status", "action"),
    [(S.OPEN, A.RESOLVE), (S.RESOLVED, A.CLOSE), (S.OPEN, A.CLOSE)],
)
def test_blank_optional_comments_are_dropped(status: TicketStatus, action: TicketAction) -> None:
    rule = require_transition(access(R.TECH_LEAD), action, status)
    inputs = valid_inputs(status, action) | {"comment": "   "}

    result = apply_transition(rule, state(status), now=NOW, **inputs)

    assert result.comment is None


def test_workflow_changes_record_status_and_resolution() -> None:
    before = state(S.CLOSED)
    after = WorkflowState(S.REOPENED, None, None, None)

    assert workflow_changes(before, after) == [
        FieldChange(HistoryField.STATUS, "closed", "reopened"),
        FieldChange(HistoryField.RESOLUTION, "fixed", None),
    ]


def test_workflow_changes_skip_an_unchanged_resolution() -> None:
    before = state(S.RESOLVED)
    after = replace(before, status=S.CLOSED, closed_at=NOW)

    assert workflow_changes(before, after) == [
        FieldChange(HistoryField.STATUS, "resolved", "closed"),
    ]
