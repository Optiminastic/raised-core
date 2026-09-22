"""Jira classic workflow: which actions apply to which status, for whom, and their side effects."""

from dataclasses import dataclass, replace
from datetime import datetime

from app.core.errors import FieldError, InvalidTransitionError, ValidationError
from app.domain.enums import HistoryField, TicketAction, TicketResolution, TicketStatus
from app.domain.tickets import (
    UNRESOLVED_STATUSES,
    FieldChange,
    TicketAccess,
    TicketRole,
    changed_fields,
    ensure_role,
    holds_any_role,
    normalize_comment_body,
)

RESOLUTION_FIELD = "resolution"
COMMENT_FIELD = "comment"
RESOLUTION_REQUIRED_MESSAGE = "Choose a resolution."
RESOLUTION_NOT_USED_MESSAGE = "A resolution cannot be set with this action."
REOPEN_COMMENT_REQUIRED_MESSAGE = "Explain why the ticket is being reopened."
COMMENT_NOT_USED_MESSAGE = "A comment cannot be added with this action."
TRANSITION_FORBIDDEN_DETAIL = "You do not have permission to change the status of this ticket."

WORKERS = frozenset({TicketRole.ASSIGNEE, TicketRole.PROJECT_LEAD, TicketRole.TECH_LEAD})
CONFIRMERS = frozenset({TicketRole.REPORTER, TicketRole.PROJECT_LEAD, TicketRole.TECH_LEAD})
LEADS = frozenset({TicketRole.PROJECT_LEAD, TicketRole.TECH_LEAD})


@dataclass(frozen=True)
class TransitionRule:
    action: TicketAction
    from_statuses: frozenset[TicketStatus]
    to_status: TicketStatus
    allowed_roles: frozenset[TicketRole]
    requires_resolution: bool = False
    accepts_comment: bool = False
    requires_comment: bool = False


@dataclass(frozen=True)
class WorkflowState:
    status: TicketStatus
    resolution: TicketResolution | None
    resolved_at: datetime | None
    closed_at: datetime | None


@dataclass(frozen=True)
class TransitionResult:
    state: WorkflowState
    comment: str | None


# The Workflow table of the spec, in menu order. At most one rule matches an action and status.
TRANSITION_RULES = (
    TransitionRule(
        action=TicketAction.START_PROGRESS,
        from_statuses=frozenset({TicketStatus.OPEN, TicketStatus.REOPENED}),
        to_status=TicketStatus.IN_PROGRESS,
        allowed_roles=WORKERS,
    ),
    TransitionRule(
        action=TicketAction.STOP_PROGRESS,
        from_statuses=frozenset({TicketStatus.IN_PROGRESS}),
        to_status=TicketStatus.OPEN,
        allowed_roles=WORKERS,
    ),
    TransitionRule(
        action=TicketAction.RESOLVE,
        from_statuses=UNRESOLVED_STATUSES,
        to_status=TicketStatus.RESOLVED,
        allowed_roles=WORKERS,
        requires_resolution=True,
        accepts_comment=True,
    ),
    TransitionRule(
        action=TicketAction.CLOSE,
        from_statuses=frozenset({TicketStatus.RESOLVED}),
        to_status=TicketStatus.CLOSED,
        allowed_roles=CONFIRMERS | {TicketRole.SYSTEM},
        accepts_comment=True,
    ),
    TransitionRule(
        action=TicketAction.CLOSE,
        from_statuses=UNRESOLVED_STATUSES,
        to_status=TicketStatus.CLOSED,
        allowed_roles=LEADS,
        requires_resolution=True,
        accepts_comment=True,
    ),
    TransitionRule(
        action=TicketAction.REOPEN,
        from_statuses=frozenset({TicketStatus.RESOLVED, TicketStatus.CLOSED}),
        to_status=TicketStatus.REOPENED,
        allowed_roles=CONFIRMERS,
        accepts_comment=True,
        requires_comment=True,
    ),
)


def find_rule(action: TicketAction, status: TicketStatus) -> TransitionRule | None:
    return next(
        (
            rule
            for rule in TRANSITION_RULES
            if rule.action == action and status in rule.from_statuses
        ),
        None,
    )


def allowed_transitions(access: TicketAccess, status: TicketStatus) -> tuple[TicketAction, ...]:
    if access.project_archived:
        return ()
    return tuple(
        rule.action
        for rule in TRANSITION_RULES
        if status in rule.from_statuses and holds_any_role(access, rule.allowed_roles)
    )


def require_transition(
    access: TicketAccess, action: TicketAction, status: TicketStatus
) -> TransitionRule:
    """A stale action is `invalid_transition` first, then permission, then an archived project."""
    rule = find_rule(action, status)
    if rule is None:
        raise InvalidTransitionError()
    ensure_role(access, rule.allowed_roles, forbidden_detail=TRANSITION_FORBIDDEN_DETAIL)
    return rule


def apply_transition(
    rule: TransitionRule,
    current: WorkflowState,
    *,
    resolution: TicketResolution | None,
    comment: str | None,
    now: datetime,
) -> TransitionResult:
    cleaned_comment = normalize_comment_body(comment)
    _validate_inputs(rule, resolution=resolution, comment=cleaned_comment)
    return TransitionResult(
        state=_next_state(rule, current, resolution=resolution, now=now),
        comment=cleaned_comment,
    )


def workflow_changes(before: WorkflowState, after: WorkflowState) -> list[FieldChange]:
    return changed_fields(
        [
            (HistoryField.STATUS, before.status, after.status),
            (HistoryField.RESOLUTION, before.resolution, after.resolution),
        ]
    )


def _validate_inputs(
    rule: TransitionRule, *, resolution: TicketResolution | None, comment: str | None
) -> None:
    errors: list[FieldError] = []
    if rule.requires_resolution and resolution is None:
        errors.append(FieldError(RESOLUTION_FIELD, RESOLUTION_REQUIRED_MESSAGE))
    if not rule.requires_resolution and resolution is not None:
        errors.append(FieldError(RESOLUTION_FIELD, RESOLUTION_NOT_USED_MESSAGE))
    if rule.requires_comment and comment is None:
        errors.append(FieldError(COMMENT_FIELD, REOPEN_COMMENT_REQUIRED_MESSAGE))
    if not rule.accepts_comment and comment is not None:
        errors.append(FieldError(COMMENT_FIELD, COMMENT_NOT_USED_MESSAGE))
    if errors:
        raise ValidationError(errors)


def _next_state(
    rule: TransitionRule,
    current: WorkflowState,
    *,
    resolution: TicketResolution | None,
    now: datetime,
) -> WorkflowState:
    moved = replace(current, status=rule.to_status)
    if rule.requires_resolution:
        moved = replace(moved, resolution=resolution)
    if rule.action == TicketAction.RESOLVE:
        return replace(moved, resolved_at=now)
    if rule.action == TicketAction.CLOSE:
        return replace(moved, closed_at=now)
    if rule.action == TicketAction.REOPEN:
        # Jira behavior: reopening forgets the resolution and keeps the assignee.
        return replace(moved, resolution=None, resolved_at=None, closed_at=None)
    return moved
