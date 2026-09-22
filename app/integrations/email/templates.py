"""Ticket notification emails.

An email says who did what on which ticket and links to it. It never carries the ticket
description or comment text. Every dynamic value is HTML-escaped in the HTML part.
"""

from dataclasses import dataclass
from enum import StrEnum
from html import escape
from string import Template
from urllib.parse import urlsplit

from app.integrations.email.base import OutgoingEmail
from app.integrations.email.constants import (
    PRODUCT_NAME,
    SYSTEM_ACTOR_NAME,
    TICKET_LINK_SCHEMES,
)


class TicketEmailKind(StrEnum):
    """Notification kinds that also send an email."""

    ASSIGNED = "assigned"
    MENTIONED = "mentioned"
    RESOLVED = "resolved"
    REOPENED = "reopened"


@dataclass(frozen=True)
class _Wording:
    headline: str
    summary: str
    reason: str


_WORDING = {
    TicketEmailKind.ASSIGNED: _Wording(
        headline="{actor} assigned you {key}",
        summary="{actor} assigned {key} to you.",
        reason="You received this email because the ticket was assigned to you.",
    ),
    TicketEmailKind.MENTIONED: _Wording(
        headline="{actor} mentioned you on {key}",
        summary="{actor} mentioned you in a comment on {key}.",
        reason="You received this email because someone mentioned you.",
    ),
    TicketEmailKind.RESOLVED: _Wording(
        headline="{actor} resolved {key}",
        summary="{actor} resolved {key}.",
        reason="You received this email because you reported this ticket.",
    ),
    TicketEmailKind.REOPENED: _Wording(
        headline="{actor} reopened {key}",
        summary="{actor} reopened {key}.",
        reason="You received this email because the ticket is assigned to you.",
    ),
}

_TEXT_TEMPLATE = Template(
    """$summary

$key: $title

View the ticket: $url

$reason
"""
)

# Single column, inline styles only (many mail clients drop <style>), no remote resources.
_COLOR_TEXT = "#172b4d"
_COLOR_MUTED = "#5e6c84"
_COLOR_LINK = "#0b57d0"
_COLOR_PAGE = "#f4f5f7"
_FONT_STACK = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
_HTML_STYLES = {
    "page_style": f"margin:0;padding:0;background-color:{_COLOR_PAGE};",
    "outer_cell_style": "padding:24px 16px;",
    "card_style": "max-width:560px;background-color:#ffffff;"
    "border:1px solid #dfe1e6;border-radius:8px;",
    "content_style": f"padding:24px;font-family:{_FONT_STACK};"
    f"font-size:16px;line-height:24px;color:{_COLOR_TEXT};",
    "product_style": f"margin:0 0 16px;font-size:14px;font-weight:600;color:{_COLOR_MUTED};",
    "heading_style": "margin:0 0 16px;font-size:18px;line-height:26px;font-weight:600;"
    f"color:{_COLOR_TEXT};",
    "ticket_style": "margin:0 0 24px;",
    "button_row_style": "margin:0 0 16px;",
    "button_style": f"display:inline-block;padding:10px 16px;background-color:{_COLOR_LINK};"
    "color:#ffffff;font-weight:600;text-decoration:none;border-radius:6px;",
    "link_row_style": f"margin:0 0 24px;font-size:14px;line-height:20px;color:{_COLOR_MUTED};"
    "word-break:break-all;",
    "link_style": f"color:{_COLOR_LINK};",
    "reason_style": f"margin:0;font-size:14px;line-height:20px;color:{_COLOR_MUTED};",
}
_LAYOUT_TABLE = 'role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"'

_HTML_TEMPLATE = Template(
    """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>$subject</title>
</head>
<body style="$page_style">
<table $layout_table style="$page_style">
<tr>
<td align="center" style="$outer_cell_style">
<table $layout_table style="$card_style">
<tr>
<td style="$content_style">
<p style="$product_style">$product</p>
<h1 style="$heading_style">$summary</h1>
<p style="$ticket_style"><strong>$key</strong>: $title</p>
<p style="$button_row_style"><a href="$url" style="$button_style">View $key</a></p>
<p style="$link_row_style">Or open this link: <a href="$url" style="$link_style">$url</a></p>
<p style="$reason_style">$reason</p>
</td>
</tr>
</table>
</td>
</tr>
</table>
</body>
</html>
"""
)


def render_ticket_email(
    kind: TicketEmailKind,
    *,
    to: str,
    ticket_key: str,
    ticket_title: str,
    actor_name: str | None,
    ticket_url: str,
) -> OutgoingEmail:
    """Build the email for one notification. `actor_name` None means the system acted."""
    wording = _WORDING[TicketEmailKind(kind)]
    _ensure_web_link(ticket_url)
    actor = _single_line(actor_name) if actor_name else SYSTEM_ACTOR_NAME
    key = _single_line(ticket_key)
    title = _single_line(ticket_title)
    headline = wording.headline.format(actor=actor, key=key)
    summary = wording.summary.format(actor=actor, key=key)
    subject = f"{headline}: {title}"

    text_body = _TEXT_TEMPLATE.substitute(
        summary=summary, key=key, title=title, url=ticket_url, reason=wording.reason
    )
    html_body = _HTML_TEMPLATE.substitute(
        _HTML_STYLES,
        layout_table=_LAYOUT_TABLE,
        subject=escape(subject),
        product=escape(PRODUCT_NAME),
        summary=escape(summary),
        key=escape(key),
        title=escape(title),
        url=escape(ticket_url),
        reason=escape(wording.reason),
    )
    return OutgoingEmail(to=to, subject=subject, text_body=text_body, html_body=html_body)


def _single_line(value: str) -> str:
    return " ".join(value.split())


def _ensure_web_link(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in TICKET_LINK_SCHEMES or not parts.netloc:
        raise ValueError("ticket_url must be an absolute http or https URL")
