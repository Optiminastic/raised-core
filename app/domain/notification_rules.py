"""Who hears about a ticket event, in the app and by email (spec "Notifications").

- The actor is never notified about their own action.
- Each recipient gets at most one notification per action: `mentioned` beats `assigned`,
  which beats the kinds watchers receive.
- Everyone who gets an email also gets the in-app notification, so every email has a
  notification id (a reporter who stopped watching still hears that their ticket was resolved).
- Deactivated users are never notified (Jira skips inactive users).
- A new ticket's notification shows no actor, because the system assigned it; the reporter is
  still the acting user, so a lead reporting in their own project hears nothing. Automatic
  reassignments work the same way with the person whose change moved the tickets.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from app.domain.enums import NotificationKind, TicketAction, UserStatus


class NotificationEvent(StrEnum):
    CREATED = "created"
    REASSIGNED = "reassigned"
    # Lead change, member removal, or deactivation moved the ticket.
    AUTO_REASSIGNED = "auto_reassigned"
    COMMENTED = "commented"
    COMMENT_EDITED = "comment_edited"
    PROGRESS_CHANGED = "progress_changed"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    CLOSED = "closed"
    AUTO_CLOSED = "auto_closed"


class Audience(StrEnum):
    ASSIGNEE = "assignee"
    REPORTER = "reporter"
    WATCHERS = "watchers"


@dataclass(frozen=True)
class EventRule:
    kind: NotificationKind
    in_app: frozenset[Audience]
    email: frozenset[Audience] = frozenset()
    accepts_mentions: bool = False
    by_system: bool = False
    # False when the notification should read as the system's doing although a person acted.
    records_actor: bool = True


@dataclass(frozen=True)
class TicketPeople:
    """The ticket's people after the change; the reporter is needed only by events that use it."""

    assignee_id: UUID
    reporter_id: UUID | None = None
    watcher_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class PlannedNotification:
    recipient_id: UUID
    kind: NotificationKind
    send_email: bool


_ASSIGNEE = frozenset({Audience.ASSIGNEE})
_REPORTER = frozenset({Audience.REPORTER})
_WATCHERS = frozenset({Audience.WATCHERS})

# The spec's Notifications table. Mentioned users always get `mentioned` in the app and by email.
EVENT_RULES: dict[NotificationEvent, EventRule] = {
    # Auto-assigned on create: "Raise assigned you AVR-42", not "Reporter assigned you AVR-42".
    NotificationEvent.CREATED: EventRule(
        NotificationKind.ASSIGNED, _ASSIGNEE, _ASSIGNEE, records_actor=False
    ),
    NotificationEvent.REASSIGNED: EventRule(NotificationKind.ASSIGNED, _ASSIGNEE, _ASSIGNEE),
    # Shown as the system's move, but the person whose change caused it (a lead removing a
    # member, say) is still not told about tickets moved to them. A bulk move sends no email.
    NotificationEvent.AUTO_REASSIGNED: EventRule(
        NotificationKind.ASSIGNED, _ASSIGNEE, records_actor=False
    ),
    NotificationEvent.COMMENTED: EventRule(
        NotificationKind.COMMENTED, _WATCHERS, accepts_mentions=True
    ),
    # An edit notifies only the users it newly mentions.
    NotificationEvent.COMMENT_EDITED: EventRule(
        NotificationKind.COMMENTED, frozenset(), accepts_mentions=True
    ),
    NotificationEvent.PROGRESS_CHANGED: EventRule(NotificationKind.STATUS_CHANGED, _WATCHERS),
    NotificationEvent.RESOLVED: EventRule(
        NotificationKind.RESOLVED, _WATCHERS, _REPORTER, accepts_mentions=True
    ),
    NotificationEvent.REOPENED: EventRule(
        NotificationKind.REOPENED, _WATCHERS, _ASSIGNEE, accepts_mentions=True
    ),
    NotificationEvent.CLOSED: EventRule(NotificationKind.CLOSED, _WATCHERS, accepts_mentions=True),
    NotificationEvent.AUTO_CLOSED: EventRule(
        NotificationKind.AUTO_CLOSED, _REPORTER | _ASSIGNEE, by_system=True
    ),
}

TRANSITION_EVENTS: dict[TicketAction, NotificationEvent] = {
    TicketAction.START_PROGRESS: NotificationEvent.PROGRESS_CHANGED,
    TicketAction.STOP_PROGRESS: NotificationEvent.PROGRESS_CHANGED,
    TicketAction.RESOLVE: NotificationEvent.RESOLVED,
    TicketAction.CLOSE: NotificationEvent.CLOSED,
    TicketAction.REOPEN: NotificationEvent.REOPENED,
}

# Lower wins when one action would notify a recipient in several ways.
KIND_RANKS: dict[NotificationKind, int] = {
    NotificationKind.MENTIONED: 0,
    NotificationKind.ASSIGNED: 1,
}
WATCHER_KIND_RANK = 2

NOTIFIABLE_STATUSES = frozenset({UserStatus.ACTIVE, UserStatus.INVITED})


def event_for_transition(action: TicketAction) -> NotificationEvent:
    return TRANSITION_EVENTS[action]


def notifies_watchers(event: NotificationEvent) -> bool:
    return Audience.WATCHERS in EVENT_RULES[event].in_app


def sends_email(event: NotificationEvent) -> bool:
    """Whether the event emails anyone besides mentioned users."""
    return bool(EVENT_RULES[event].email)


def kind_rank(kind: NotificationKind) -> int:
    return KIND_RANKS.get(kind, WATCHER_KIND_RANK)


def recorded_actor_id(event: NotificationEvent, actor_id: UUID | None) -> UUID | None:
    """The actor stored on the notification and named in its email; None reads as the system.

    Exclusion always uses the person who acted, whatever this returns.
    """
    return actor_id if EVENT_RULES[event].records_actor else None


def plan_notifications(
    event: NotificationEvent,
    *,
    actor_id: UUID | None,
    people: TicketPeople,
    mentioned_ids: Iterable[UUID] = (),
) -> tuple[PlannedNotification, ...]:
    """Recipients in the order they were first reached: mentions, then people, then watchers.

    `actor_id` is None only for system events.
    """
    rule = EVENT_RULES[event]
    mentions = tuple(mentioned_ids)
    _validate(event, rule, actor_id=actor_id, people=people, mentions=mentions)

    kinds: dict[UUID, NotificationKind] = {}
    emailed: set[UUID] = set()

    def offer(recipient_id: UUID, kind: NotificationKind, *, email: bool) -> None:
        if recipient_id == actor_id:
            return
        current = kinds.get(recipient_id)
        if current is None or kind_rank(kind) < kind_rank(current):
            kinds[recipient_id] = kind
        if email:
            emailed.add(recipient_id)

    for recipient_id in mentions:
        offer(recipient_id, NotificationKind.MENTIONED, email=True)
    for audience in (Audience.ASSIGNEE, Audience.REPORTER, Audience.WATCHERS):
        if audience not in rule.in_app | rule.email:
            continue
        for recipient_id in _members(audience, people):
            offer(recipient_id, rule.kind, email=audience in rule.email)

    return tuple(
        PlannedNotification(
            recipient_id=recipient_id,
            kind=kind,
            # Mentions always email; otherwise the event's kind reached an email audience.
            send_email=recipient_id in emailed,
        )
        for recipient_id, kind in kinds.items()
    )


def notifiable_only(
    planned: Iterable[PlannedNotification], statuses: Mapping[UUID, UserStatus]
) -> tuple[PlannedNotification, ...]:
    """Drops recipients who are deactivated or unknown (for example a stale mention id)."""
    return tuple(item for item in planned if statuses.get(item.recipient_id) in NOTIFIABLE_STATUSES)


def _members(audience: Audience, people: TicketPeople) -> tuple[UUID, ...]:
    if audience == Audience.ASSIGNEE:
        return (people.assignee_id,)
    if audience == Audience.REPORTER:
        return () if people.reporter_id is None else (people.reporter_id,)
    return people.watcher_ids


def _validate(
    event: NotificationEvent,
    rule: EventRule,
    *,
    actor_id: UUID | None,
    people: TicketPeople,
    mentions: tuple[UUID, ...],
) -> None:
    """Guards against wiring mistakes that would silently notify the wrong people."""
    if rule.by_system and actor_id is not None:
        raise ValueError(f"{event} is a system event and has no actor")
    if not rule.by_system and actor_id is None:
        raise ValueError(f"{event} needs the actor who caused it")
    if mentions and not rule.accepts_mentions:
        raise ValueError(f"{event} carries no comment, so it cannot mention anyone")
    if Audience.REPORTER in rule.in_app | rule.email and people.reporter_id is None:
        raise ValueError(f"{event} notifies the reporter, so reporter_id is required")
