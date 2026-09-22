"""Mention tokens in comment markdown: `@[Display Name](user:<uuid>)`."""

from uuid import UUID, uuid4

import pytest

from app.domain.enums import UserStatus
from app.domain.mentions import added_mention_ids, extract_mention_ids, resolve_mentions

ADA = UUID("0b8d6d8e-3f6a-4d1e-9d35-5a1c2f9f7a10")
BOB = UUID("9f4b1c2d-7e8f-4a5b-8c6d-1e2f3a4b5c6d")
CARA = UUID("3c2a5d6e-1f2a-4b3c-9d4e-5f6a7b8c9d0e")


def mention(name: str, user_id: UUID | str) -> str:
    return f"@[{name}](user:{user_id})"


def test_finds_no_mentions_in_plain_text() -> None:
    assert extract_mention_ids("Works for me, closing. Email me at ada@optiminastic.com") == []


def test_extracts_mentions_in_order_of_first_appearance_without_duplicates() -> None:
    body = (
        f"{mention('Bob', BOB)} and {mention('Ada Lovelace', ADA)}, please check.\n"
        f"Thanks {mention('Bob', BOB)}!{mention('Cara', CARA)}"
    )

    assert extract_mention_ids(body) == [BOB, ADA, CARA]


def test_accepts_uppercase_ids_and_display_names_with_punctuation() -> None:
    body = mention("O'Neil (Ops) - on call", str(ADA).upper())

    assert extract_mention_ids(body) == [ADA]


@pytest.mark.parametrize(
    "body",
    [
        f"[Ada](user:{ADA})",
        f"@[](user:{ADA})",
        f"@[Ada](user:{str(ADA)[:-1]})",
        f"@[Ada](user:{ADA}0)",
        "@[Ada](user:not-a-uuid)",
        f"@[Ada](member:{ADA})",
        f"@[Ada] (user:{ADA})",
        f"@[Ada](user: {ADA})",
        f"@[Ada\nLovelace](user:{ADA})",
        f"@[Ada](user:{ADA}",
        f"@[Ada](user:{str(ADA).replace('-', '')})",
    ],
)
def test_ignores_malformed_tokens(body: str) -> None:
    assert extract_mention_ids(body) == []


def test_keeps_valid_tokens_next_to_malformed_ones() -> None:
    body = f"@[Ada](user:nope) {mention('Bob', BOB)}"

    assert extract_mention_ids(body) == [BOB]


def test_added_mentions_are_those_missing_from_the_old_body() -> None:
    old = f"{mention('Ada', ADA)} can you look?"
    new = (
        f"{mention('Cara', CARA)} and {mention('Ada', ADA)} and {mention('Bob', BOB)} can you look?"
    )

    assert added_mention_ids(old, new) == [CARA, BOB]


def test_removing_or_keeping_mentions_adds_none() -> None:
    old = f"{mention('Ada', ADA)} {mention('Bob', BOB)}"

    assert added_mention_ids(old, mention("Ada", ADA)) == []
    assert added_mention_ids(old, old) == []


def test_a_renamed_token_for_the_same_user_is_not_a_new_mention() -> None:
    assert added_mention_ids(mention("Ada", ADA), mention("Ada Lovelace", ADA)) == []


def test_resolving_keeps_active_and_invited_users_in_mention_order() -> None:
    unknown = uuid4()
    statuses = {
        ADA: UserStatus.INVITED,
        BOB: UserStatus.DEACTIVATED,
        CARA: UserStatus.ACTIVE,
    }

    assert resolve_mentions([CARA, unknown, BOB, ADA], statuses) == [CARA, ADA]


def test_resolving_nothing_returns_nothing() -> None:
    assert resolve_mentions([], {ADA: UserStatus.ACTIVE}) == []
