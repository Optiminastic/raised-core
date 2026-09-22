"""Session tokens that were not issued by Raise, or no longer apply, never sign anyone in.

Each forged or damaged token is sent to a read and to a mutation. Deactivated, invited, and
unknown users are covered for every route in test_authentication_guard.py.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.config import Settings
from app.core.constants import SESSION_TTL
from app.core.security import create_session_token
from app.models import User
from tests.security.support import (
    TOKEN_SEGMENT_SEPARATOR,
    Operation,
    mint_token,
    unsigned_token,
    use_session_token,
    with_payload_of,
)
from tests.support.factories import create_user

NOT_AUTHENTICATED = "not_authenticated"
SESSION_EXPIRED = "session_expired"
ANOTHER_SECRET = "another-secret-that-is-at-least-32-characters-long"
STRONGER_ALGORITHM = "HS512"
ONE_SECOND = timedelta(seconds=1)
ONE_HOUR = timedelta(hours=1)
SIGNATURE_CHARACTERS_KEPT = -4
TARGETS = [Operation("GET", "/api/auth/me"), Operation("POST", "/api/tickets")]


@dataclass(frozen=True)
class People:
    member: User
    tech_lead: User
    secret: str
    now: datetime


TokenFactory = Callable[[People], str]


def _claims(subject: object, now: datetime, **overrides: Any) -> dict[str, Any]:
    claims: dict[str, Any] = {
        "sub": str(subject),
        "iat": int(now.timestamp()),
        "exp": int((now + SESSION_TTL).timestamp()),
    }
    claims.update(overrides)
    return {name: value for name, value in claims.items() if value is not None}


def _without(claim: str) -> TokenFactory:
    return lambda people: mint_token(
        _claims(people.member.id, people.now, **{claim: None}), secret=people.secret
    )


def _signed(**overrides: Any) -> TokenFactory:
    return lambda people: mint_token(
        _claims(people.member.id, people.now, **overrides), secret=people.secret
    )


def _valid(people: People) -> str:
    return create_session_token(people.member.id, people.secret, people.now)


def _tech_lead_payload_on_member_signature(people: People) -> str:
    tech_lead_token = mint_token(
        _claims(people.tech_lead.id, people.now), secret=ANOTHER_SECRET
    )
    return with_payload_of(_valid(people), tech_lead_token)


def _truncated_signature(people: People) -> str:
    return _valid(people)[:SIGNATURE_CHARACTERS_KEPT]


def _only_header_and_payload(people: People) -> str:
    return TOKEN_SEGMENT_SEPARATOR.join(_valid(people).split(TOKEN_SEGMENT_SEPARATOR)[:2])


REJECTED_TOKENS: dict[str, tuple[TokenFactory, str]] = {
    "signed_with_another_secret": (
        lambda people: mint_token(_claims(people.member.id, people.now), secret=ANOTHER_SECRET),
        NOT_AUTHENTICATED,
    ),
    "alg_none_without_signature": (
        lambda people: unsigned_token(_claims(people.tech_lead.id, people.now)),
        NOT_AUTHENTICATED,
    ),
    "hs512_with_the_real_secret": (
        lambda people: mint_token(
            _claims(people.member.id, people.now),
            secret=people.secret,
            algorithm=STRONGER_ALGORITHM,
        ),
        NOT_AUTHENTICATED,
    ),
    "payload_swapped_to_the_tech_lead": (
        _tech_lead_payload_on_member_signature,
        NOT_AUTHENTICATED,
    ),
    "truncated_signature": (_truncated_signature, NOT_AUTHENTICATED),
    "missing_signature_segment": (_only_header_and_payload, NOT_AUTHENTICATED),
    "expired": (
        lambda people: create_session_token(
            people.member.id, people.secret, people.now - SESSION_TTL - ONE_SECOND
        ),
        SESSION_EXPIRED,
    ),
    "issued_in_the_future": (
        _signed(iat=int((utc_now() + ONE_HOUR).timestamp())),
        NOT_AUTHENTICATED,
    ),
    "not_valid_before_the_future": (
        _signed(nbf=int((utc_now() + ONE_HOUR).timestamp())),
        NOT_AUTHENTICATED,
    ),
    "missing_sub": (_without("sub"), NOT_AUTHENTICATED),
    "missing_exp": (_without("exp"), NOT_AUTHENTICATED),
    "missing_iat": (_without("iat"), NOT_AUTHENTICATED),
    "sub_is_not_a_uuid": (_signed(sub="tech.lead@optiminastic.com"), NOT_AUTHENTICATED),
    "sub_is_a_number": (_signed(sub=1), NOT_AUTHENTICATED),
    "sub_of_an_unknown_user": (_signed(sub=str(uuid4())), NOT_AUTHENTICATED),
    "exp_is_not_a_number": (_signed(exp="never"), NOT_AUTHENTICATED),
    "empty_cookie": (lambda _: "", NOT_AUTHENTICATED),
    "not_a_jwt": (lambda _: "raise-session", NOT_AUTHENTICATED),
}


@pytest.fixture
def people(db_session: Session, settings: Settings) -> People:
    return People(
        member=create_user(db_session),
        tech_lead=create_user(db_session, is_tech_lead=True),
        secret=settings.session_secret.get_secret_value(),
        now=utc_now(),
    )


def test_a_valid_token_signs_the_member_in(client: TestClient, people: People) -> None:
    use_session_token(client, _valid(people))

    response = client.get("/api/auth/me")

    assert response.status_code == 200
    assert UUID(response.json()["id"]) == people.member.id


# Minting the HS512 forgery with the 47-character test secret warns about key length.
@pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")
@pytest.mark.parametrize("target", TARGETS, ids=str)
@pytest.mark.parametrize("case", list(REJECTED_TOKENS))
def test_rejects_forged_or_damaged_tokens(
    client: TestClient, people: People, case: str, target: Operation
) -> None:
    build_token, expected_error = REJECTED_TOKENS[case]
    use_session_token(client, build_token(people))

    response = client.request(target.method, target.url)

    assert response.status_code == 401
    assert response.json()["error"] == expected_error
