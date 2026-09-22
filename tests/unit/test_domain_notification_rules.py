"""Notification recipients per event, actor exclusion, dedupe priority, and email recipients."""

from uuid import UUID, uuid4

import pytest

from app.domain.enums import NotificationKind, TicketAction, UserStatus
from app.domain.notification_rules import (
    EVENT_RULES,
    NotificationEvent,
    PlannedNotification,
    TicketPeople,
    event_for_transition,
    kind_rank,
    notifiable_only,
    notifies_watchers,
    plan_notifications,
    recorded_actor_id,
    sends_email,
)
from app.integrations.email.templates import TicketEmailKind

E = NotificationEvent
K = NotificationKind

REPORTER = uuid4()
ASSIGNEE = uuid4()
WATCHER = uuid4()
MENTIONED = uuid4()
ACTOR = uuid4()

SYSTEM_EVENTS = {E.AUTO_CLOSED}
# Shown without an actor; automatic reassignments are still caused by a person's change.
ACTORLESS_EVENTS = {E.CREATED, E.AUTO_REASSIGNED, E.AUTO_CLOSED}
AUTOMATIC_EVENTS = {E.AUTO_REASSIGNED, E.AUTO_CLOSED}
PERSON_EVENTS = [event for event in NotificationEvent if event not in SYSTEM_EVENTS]
MENTION_EVENTS = [E.COMMENTED, E.COMMENT_EDITED, E.RESOLVED, E.REOPENED, E.CLOSED]
MENTIONLESS_EVENTS = [event for event in NotificationEvent if event not in MENTION_EVENTS]

# The actor is a bystander; the reporter and assignee watch, as they do after create.
PEOPLE = TicketPeople(
    assignee_id=ASSIGNEE, reporter_id=REPORTER, watcher_ids=(REPORTER, ASSIGNEE, WATCHER)
)

# Spec "Notifications" table: recipient -> (kind, email) for a ticket with PEOPLE.
EXPECTED: dict[NotificationEvent, dict[UUID, tuple[NotificationKind, bool]]] = {
    E.CREATED: {ASSIGNEE: (K.ASSIGNED, True)},
    E.REASSIGNED: {ASSIGNEE: (K.ASSIGNED, True)},
    E.AUTO_REASSIGNED: {ASSIGNEE: (K.ASSIGNED, False)},
    E.COMMENTED: {
        REPORTER: (K.COMMENTED, False),
        ASSIGNEE: (K.COMMENTED, False),
        WATCHER: (K.COMMENTED, False),
    },
    E.COMMENT_EDITED: {},
    E.PROGRESS_CHANGED: {
        REPORTER: (K.STATUS_CHANGED, False),
        ASSIGNEE: (K.STATUS_CHANGED, False),
        WATCHER: (K.STATUS_CHANGED, False),
    },
    E.RESOLVED: {
        REPORTER: (K.RESOLVED, True),
        ASSIGNEE: (K.RESOLVED, False),
        WATCHER: (K.RESOLVED, False),
    },
    E.REOPENED: {
        REPORTER: (K.REOPENED, False),
        ASSIGNEE: (K.REOPENED, True),
        WATCHER: (K.REOPENED, False),
    },
    E.CLOSED: {
        REPORTER: (K.CLOSED, False),
        ASSIGNEE: (K.CLOSED, False),
        WATCHER: (K.CLOSED, False),
    },
    E.AUTO_CLOSED: {REPORTER: (K.AUTO_CLOSED, False), ASSIGNEE: (K.AUTO_CLOSED, False)},
}


def actor_for(event: NotificationEvent) -> UUID | None:
    return None if event in SYSTEM_EVENTS else ACTOR


def plan(
    event: NotificationEvent,
    *,
    actor_id: UUID | None | str = "default",
    people: TicketPeople = PEOPLE,
    mentioned_ids: tuple[UUID, ...] = (),
) -> tuple[PlannedNotification, ...]:
    return plan_notifications(
        event,
        actor_id=actor_for(event) if actor_id == "default" else actor_id,  # type: ignore[arg-type]
        people=people,
        mentioned_ids=mentioned_ids,
    )


def as_dict(planned: tuple[PlannedNotification, ...]) -> dict[UUID, tuple[NotificationKind, bool]]:
    return {item.recipient_id: (item.kind, item.send_email) for item in planned}


def test_every_event_has_a_rule() -> None:
    assert set(EVENT_RULES) == set(NotificationEvent)
    assert set(EXPECTED) == set(NotificationEvent)


@pytest.mark.parametrize("event", list(NotificationEvent))
def test_recipients_and_emails_per_event(event: NotificationEvent) -> None:
    assert as_dict(plan(event)) == EXPECTED[event]


@pytest.mark.parametrize("event", list(NotificationEvent))
def test_each_recipient_is_notified_once(event: NotificationEvent) -> None:
    mentions = (MENTIONED, WATCHER, MENTIONED) if event in MENTION_EVENTS else ()
    people = TicketPeople(
        assignee_id=ASSIGNEE,
        reporter_id=REPORTER,
        watcher_ids=(WATCHER, WATCHER, REPORTER, ASSIGNEE, REPORTER),
    )

    planned = plan(event, people=people, mentioned_ids=mentions)

    recipients = [item.recipient_id for item in planned]
    assert len(recipients) == len(set(recipients))


@pytest.mark.parametrize("event", PERSON_EVENTS)
@pytest.mark.parametrize("actor", [REPORTER, ASSIGNEE, WATCHER, MENTIONED])
def test_the_actor_is_never_notified(event: NotificationEvent, actor: UUID) -> None:
    mentions = (MENTIONED,) if event in MENTION_EVENTS else ()

    planned = plan(event, actor_id=actor, mentioned_ids=mentions)

    assert actor not in as_dict(planned)


@pytest.mark.parametrize("event", PERSON_EVENTS)
def test_the_actor_is_excluded_but_everyone_else_still_hears(event: NotificationEvent) -> None:
    planned = as_dict(plan(event, actor_id=WATCHER))

    expected = {key: value for key, value in EXPECTED[event].items() if key != WATCHER}
    assert planned == expected


def test_a_lead_reporting_in_their_own_project_gets_no_self_notification() -> None:
    lead = uuid4()
    people = TicketPeople(assignee_id=lead, reporter_id=lead, watcher_ids=(lead,))

    assert plan(E.CREATED, actor_id=lead, people=people) == ()


def test_a_new_ticket_is_shown_as_assigned_by_the_system() -> None:
    assert recorded_actor_id(E.CREATED, ACTOR) is None


def test_the_reporter_is_still_the_actor_excluded_from_a_new_ticket() -> None:
    people = TicketPeople(assignee_id=ASSIGNEE, reporter_id=ACTOR, watcher_ids=(ACTOR, ASSIGNEE))

    assert as_dict(plan(E.CREATED, actor_id=ACTOR, people=people)) == {ASSIGNEE: (K.ASSIGNED, True)}


@pytest.mark.parametrize(
    "event", [event for event in PERSON_EVENTS if event not in ACTORLESS_EVENTS]
)
def test_other_person_events_record_who_acted(event: NotificationEvent) -> None:
    assert recorded_actor_id(event, ACTOR) == ACTOR


@pytest.mark.parametrize("event", sorted(SYSTEM_EVENTS))
def test_system_events_record_no_actor(event: NotificationEvent) -> None:
    assert recorded_actor_id(event, None) is None


def test_a_lead_assigning_a_ticket_to_themselves_gets_no_notification() -> None:
    people = TicketPeople(assignee_id=ACTOR, reporter_id=REPORTER, watcher_ids=(REPORTER, ACTOR))

    assert plan(E.REASSIGNED, people=people) == ()


@pytest.mark.parametrize("event", MENTION_EVENTS)
def test_mentioned_users_get_an_in_app_mention_and_an_email(event: NotificationEvent) -> None:
    outsider = uuid4()

    planned = as_dict(plan(event, mentioned_ids=(outsider,)))

    assert planned[outsider] == (K.MENTIONED, True)


@pytest.mark.parametrize("event", [E.COMMENTED, E.RESOLVED, E.REOPENED, E.CLOSED])
def test_a_mention_beats_the_watcher_kind_for_a_watcher(event: NotificationEvent) -> None:
    planned = as_dict(plan(event, mentioned_ids=(WATCHER,)))

    assert planned[WATCHER] == (K.MENTIONED, True)
    others = {key: value for key, value in planned.items() if key != WATCHER}
    assert others == {key: value for key, value in EXPECTED[event].items() if key != WATCHER}


def test_a_mentioned_reporter_on_resolve_gets_one_mention_with_one_email() -> None:
    planned = plan(E.RESOLVED, mentioned_ids=(REPORTER,))

    assert [(item.kind, item.send_email) for item in planned if item.recipient_id == REPORTER] == [
        (K.MENTIONED, True)
    ]


def test_a_mentioned_assignee_on_reopen_gets_one_mention_with_one_email() -> None:
    planned = plan(E.REOPENED, mentioned_ids=(ASSIGNEE,))

    assert [(item.kind, item.send_email) for item in planned if item.recipient_id == ASSIGNEE] == [
        (K.MENTIONED, True)
    ]


def test_an_edited_comment_notifies_only_the_mentioned_users() -> None:
    added = uuid4()

    assert as_dict(plan(E.COMMENT_EDITED, mentioned_ids=(added, WATCHER))) == {
        added: (K.MENTIONED, True),
        WATCHER: (K.MENTIONED, True),
    }


def test_resolve_emails_the_reporter_even_when_they_stopped_watching() -> None:
    people = TicketPeople(assignee_id=ASSIGNEE, reporter_id=REPORTER, watcher_ids=(WATCHER,))

    assert as_dict(plan(E.RESOLVED, people=people)) == {
        REPORTER: (K.RESOLVED, True),
        WATCHER: (K.RESOLVED, False),
    }


def test_reopen_emails_the_assignee_even_when_they_stopped_watching() -> None:
    people = TicketPeople(assignee_id=ASSIGNEE, reporter_id=REPORTER, watcher_ids=(WATCHER,))

    assert as_dict(plan(E.REOPENED, people=people)) == {
        ASSIGNEE: (K.REOPENED, True),
        WATCHER: (K.REOPENED, False),
    }


@pytest.mark.parametrize("event", [E.CREATED, E.REASSIGNED, E.AUTO_REASSIGNED, E.AUTO_CLOSED])
def test_watchers_hear_nothing_about_direct_events(event: NotificationEvent) -> None:
    people = TicketPeople(assignee_id=ASSIGNEE, reporter_id=REPORTER, watcher_ids=(WATCHER,))

    assert WATCHER not in as_dict(plan(event, people=people))


def test_auto_close_notifies_a_reporter_who_is_also_the_assignee_once() -> None:
    people = TicketPeople(assignee_id=REPORTER, reporter_id=REPORTER)

    assert plan(E.AUTO_CLOSED, people=people) == (
        PlannedNotification(recipient_id=REPORTER, kind=K.AUTO_CLOSED, send_email=False),
    )


def test_an_automatic_reassignment_is_shown_as_the_system() -> None:
    assert recorded_actor_id(E.AUTO_REASSIGNED, ACTOR) is None


def test_the_person_whose_change_moved_a_ticket_to_them_is_not_notified() -> None:
    people = TicketPeople(assignee_id=ACTOR)

    assert plan(E.AUTO_REASSIGNED, actor_id=ACTOR, people=people) == ()


def test_automatic_reassignment_does_not_need_the_reporter() -> None:
    people = TicketPeople(assignee_id=ASSIGNEE)

    assert plan(E.AUTO_REASSIGNED, people=people) == (
        PlannedNotification(recipient_id=ASSIGNEE, kind=K.ASSIGNED, send_email=False),
    )


@pytest.mark.parametrize("event", sorted(AUTOMATIC_EVENTS))
def test_automatic_events_send_no_email(event: NotificationEvent) -> None:
    planned = plan(event)

    assert planned
    assert not any(item.send_email for item in planned)


@pytest.mark.parametrize("event", list(NotificationEvent))
def test_emailed_kinds_always_have_an_email_template(event: NotificationEvent) -> None:
    mentions = (MENTIONED, REPORTER, ASSIGNEE) if event in MENTION_EVENTS else ()
    email_kinds = {kind.value for kind in TicketEmailKind}

    planned = plan(event, mentioned_ids=mentions)

    assert all(item.kind in email_kinds for item in planned if item.send_email)


def test_mentioned_ranks_above_assigned_which_ranks_above_watcher_kinds() -> None:
    watcher_kinds = [kind for kind in NotificationKind if kind not in {K.MENTIONED, K.ASSIGNED}]

    assert kind_rank(K.MENTIONED) < kind_rank(K.ASSIGNED)
    assert all(kind_rank(K.ASSIGNED) < kind_rank(kind) for kind in watcher_kinds)
    assert len({kind_rank(kind) for kind in watcher_kinds}) == 1


@pytest.mark.parametrize("event", MENTIONLESS_EVENTS)
def test_events_without_a_comment_reject_mentions(event: NotificationEvent) -> None:
    with pytest.raises(ValueError, match="mention"):
        plan(event, mentioned_ids=(MENTIONED,))


@pytest.mark.parametrize("event", sorted(SYSTEM_EVENTS))
def test_system_events_reject_a_person_as_actor(event: NotificationEvent) -> None:
    with pytest.raises(ValueError, match="system"):
        plan(event, actor_id=ACTOR)


@pytest.mark.parametrize("event", PERSON_EVENTS)
def test_person_events_require_an_actor(event: NotificationEvent) -> None:
    with pytest.raises(ValueError, match="actor"):
        plan(event, actor_id=None)


@pytest.mark.parametrize("event", [E.RESOLVED, E.AUTO_CLOSED])
def test_events_for_the_reporter_require_the_reporter(event: NotificationEvent) -> None:
    with pytest.raises(ValueError, match="reporter"):
        plan(event, people=TicketPeople(assignee_id=ASSIGNEE, watcher_ids=(WATCHER,)))


@pytest.mark.parametrize(
    ("action", "event"),
    [
        (TicketAction.START_PROGRESS, E.PROGRESS_CHANGED),
        (TicketAction.STOP_PROGRESS, E.PROGRESS_CHANGED),
        (TicketAction.RESOLVE, E.RESOLVED),
        (TicketAction.CLOSE, E.CLOSED),
        (TicketAction.REOPEN, E.REOPENED),
    ],
)
def test_each_workflow_action_maps_to_an_event(
    action: TicketAction, event: NotificationEvent
) -> None:
    assert event_for_transition(action) is event


def test_every_workflow_action_has_an_event() -> None:
    assert {event_for_transition(action) for action in TicketAction} <= set(NotificationEvent)


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        (event, event in {E.COMMENTED, E.PROGRESS_CHANGED, E.RESOLVED, E.REOPENED, E.CLOSED})
        for event in NotificationEvent
    ],
)
def test_notifies_watchers(event: NotificationEvent, expected: bool) -> None:
    assert notifies_watchers(event) is expected


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        (event, event in {E.CREATED, E.REASSIGNED, E.RESOLVED, E.REOPENED})
        for event in NotificationEvent
    ],
)
def test_sends_email_apart_from_mentions(event: NotificationEvent, expected: bool) -> None:
    assert sends_email(event) is expected


def test_notifiable_only_drops_deactivated_and_unknown_users() -> None:
    invited, deactivated, unknown = uuid4(), uuid4(), uuid4()
    planned = tuple(
        PlannedNotification(recipient_id=user_id, kind=K.COMMENTED, send_email=False)
        for user_id in (WATCHER, invited, deactivated, unknown)
    )
    statuses = {
        WATCHER: UserStatus.ACTIVE,
        invited: UserStatus.INVITED,
        deactivated: UserStatus.DEACTIVATED,
    }

    kept = notifiable_only(planned, statuses)

    assert [item.recipient_id for item in kept] == [WATCHER, invited]


def test_notification_kinds_match_the_migration() -> None:
    assert [kind.value for kind in NotificationKind] == [
        "assigned",
        "mentioned",
        "commented",
        "status_changed",
        "resolved",
        "reopened",
        "closed",
        "auto_closed",
    ]
