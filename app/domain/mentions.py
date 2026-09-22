"""Mentions in comment markdown, stored as `@[Display Name](user:<uuid>)`.

Only the id identifies the user; the display name inside a token is for display and is never
trusted. Malformed tokens are plain text.
"""

import re
from collections.abc import Iterable, Mapping
from uuid import UUID

from app.domain.enums import UserStatus

_HEX = "[0-9A-Fa-f]"
_UUID = f"{_HEX}{{8}}-{_HEX}{{4}}-{_HEX}{{4}}-{_HEX}{{4}}-{_HEX}{{12}}"
MENTION_TOKEN_PATTERN = re.compile(rf"@\[[^\]\n]+\]\(user:(?P<user_id>{_UUID})\)")

MENTIONABLE_STATUSES = frozenset({UserStatus.ACTIVE, UserStatus.INVITED})


def extract_mention_ids(body: str) -> list[UUID]:
    """Mentioned user ids, unique, in order of first appearance."""
    return _unique(UUID(match.group("user_id")) for match in MENTION_TOKEN_PATTERN.finditer(body))


def added_mention_ids(old_body: str, new_body: str) -> list[UUID]:
    """Users mentioned in the new body but not in the old one, in new-body order."""
    previous = set(extract_mention_ids(old_body))
    return [user_id for user_id in extract_mention_ids(new_body) if user_id not in previous]


def resolve_mentions(
    mentioned_ids: Iterable[UUID], user_statuses: Mapping[UUID, UserStatus]
) -> list[UUID]:
    """Keep mentions of users who exist and are active or invited; unknown ids are dropped."""
    return [
        user_id for user_id in mentioned_ids if user_statuses.get(user_id) in MENTIONABLE_STATUSES
    ]


def _unique(user_ids: Iterable[UUID]) -> list[UUID]:
    return list(dict.fromkeys(user_ids))
