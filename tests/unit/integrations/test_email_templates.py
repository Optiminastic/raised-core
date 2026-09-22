import inspect
import re

import pytest

from app.integrations.email.base import OutgoingEmail
from app.integrations.email.constants import SYSTEM_ACTOR_NAME
from app.integrations.email.templates import TicketEmailKind, render_ticket_email

RECIPIENT = "dev.one@optiminastic.com"
TICKET_URL = "https://raise.optiminastic.com/tickets/AVR-42"


def render(kind: TicketEmailKind, **overrides: object) -> OutgoingEmail:
    values: dict[str, object] = {
        "to": RECIPIENT,
        "ticket_key": "AVR-42",
        "ticket_title": "Login redirect loops",
        "actor_name": "Dev Two",
        "ticket_url": TICKET_URL,
    }
    values.update(overrides)
    return render_ticket_email(kind, **values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("kind", "subject", "summary", "reason"),
    [
        (
            TicketEmailKind.ASSIGNED,
            "Dev Two assigned you AVR-42: Login redirect loops",
            "Dev Two assigned AVR-42 to you.",
            "assigned to you",
        ),
        (
            TicketEmailKind.MENTIONED,
            "Dev Two mentioned you on AVR-42: Login redirect loops",
            "Dev Two mentioned you in a comment on AVR-42.",
            "mentioned you",
        ),
        (
            TicketEmailKind.RESOLVED,
            "Dev Two resolved AVR-42: Login redirect loops",
            "Dev Two resolved AVR-42.",
            "you reported this ticket",
        ),
        (
            TicketEmailKind.REOPENED,
            "Dev Two reopened AVR-42: Login redirect loops",
            "Dev Two reopened AVR-42.",
            "assigned to you",
        ),
    ],
)
def test_each_kind_says_who_did_what(
    kind: TicketEmailKind, subject: str, summary: str, reason: str
) -> None:
    email = render(kind)

    assert email.to == RECIPIENT
    assert email.subject == subject
    for body in (email.text_body, email.html_body):
        assert summary in body
        assert "AVR-42" in body
        assert "Login redirect loops" in body
        assert reason in body


@pytest.mark.parametrize("kind", list(TicketEmailKind))
def test_link_to_the_ticket_is_present(kind: TicketEmailKind) -> None:
    email = render(kind)

    assert TICKET_URL in email.text_body
    assert f'href="{TICKET_URL}"' in email.html_body


def test_kinds_match_notification_kinds() -> None:
    assert [kind.value for kind in TicketEmailKind] == [
        "assigned",
        "mentioned",
        "resolved",
        "reopened",
    ]


def test_accepts_the_plain_notification_kind_string() -> None:
    email = render("resolved")  # type: ignore[arg-type]

    assert email.subject.startswith("Dev Two resolved AVR-42")


def test_rejects_unknown_kinds() -> None:
    with pytest.raises(ValueError, match="closed"):
        render("closed")  # type: ignore[arg-type]


def test_escapes_every_dynamic_value_in_html() -> None:
    email = render(
        TicketEmailKind.MENTIONED,
        ticket_title='<script>alert("title")</script>',
        actor_name="<img src=x onerror=alert(1)>",
        ticket_key="AVR-42<b>",
        ticket_url="https://raise.optiminastic.com/tickets/AVR-42?a=1&b=<2>",
    )

    html = email.html_body
    assert "<script>" not in html
    assert "<img" not in html
    assert "<b>" not in html
    assert "&lt;script&gt;alert(&quot;title&quot;)&lt;/script&gt;" in html
    assert "&lt;img src=x onerror=alert(1)&gt;" in html
    assert 'href="https://raise.optiminastic.com/tickets/AVR-42?a=1&amp;b=&lt;2&gt;"' in html


def test_plain_text_and_subject_keep_values_readable() -> None:
    email = render(TicketEmailKind.RESOLVED, ticket_title="Use <br> & friends")

    assert "Use <br> & friends" in email.text_body
    assert email.subject == "Dev Two resolved AVR-42: Use <br> & friends"


def test_subject_is_a_single_line() -> None:
    email = render(
        TicketEmailKind.ASSIGNED, ticket_title="Line one\r\nBcc: x@example.com", actor_name="A\nB"
    )

    assert "\n" not in email.subject
    assert "\r" not in email.subject
    assert email.subject == "A B assigned you AVR-42: Line one Bcc: x@example.com"


def test_system_actor_when_no_person_acted() -> None:
    email = render(TicketEmailKind.ASSIGNED, actor_name=None)

    assert email.subject.startswith(f"{SYSTEM_ACTOR_NAME} assigned you AVR-42")


@pytest.mark.parametrize(
    "unsafe_url", ["javascript:alert(1)", "data:text/html,hi", "//evil.example/x", "tickets/AVR-42"]
)
def test_rejects_non_http_ticket_urls(unsafe_url: str) -> None:
    with pytest.raises(ValueError, match="ticket_url"):
        render(TicketEmailKind.ASSIGNED, ticket_url=unsafe_url)


def test_html_is_simple_and_accessible() -> None:
    html = render(TicketEmailKind.ASSIGNED).html_body

    assert html.startswith("<!DOCTYPE html>")
    assert '<html lang="en">' in html
    assert '<meta charset="utf-8">' in html
    assert "<title>" in html
    assert re.search(r"<img|src=|url\(|<script|@import", html) is None
    assert 'role="presentation"' in html


def test_only_notification_facts_can_be_passed_in() -> None:
    parameters = set(inspect.signature(render_ticket_email).parameters)

    assert parameters == {"kind", "to", "ticket_key", "ticket_title", "actor_name", "ticket_url"}
