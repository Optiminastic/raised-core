from datetime import timedelta
from uuid import uuid4

import jwt
import pytest

from app.core.clock import utc_now
from app.core.constants import SESSION_TOKEN_ALGORITHM, SESSION_TTL
from app.core.errors import NotAuthenticatedError, SessionExpiredError
from app.core.security import create_session_token, decode_session_token

SECRET = "unit-test-secret-with-at-least-32-characters"
OTHER_SECRET = "another-unit-test-secret-with-32-characters"


def test_round_trip_returns_the_user_id() -> None:
    user_id = uuid4()

    token = create_session_token(user_id, SECRET, utc_now())

    assert decode_session_token(token, SECRET) == user_id


def test_expired_token_raises_session_expired() -> None:
    issued_at = utc_now() - SESSION_TTL - timedelta(minutes=1)
    token = create_session_token(uuid4(), SECRET, issued_at)

    with pytest.raises(SessionExpiredError):
        decode_session_token(token, SECRET)


def test_token_signed_with_another_secret_is_rejected() -> None:
    token = create_session_token(uuid4(), OTHER_SECRET, utc_now())

    with pytest.raises(NotAuthenticatedError):
        decode_session_token(token, SECRET)


def test_garbage_token_is_rejected() -> None:
    with pytest.raises(NotAuthenticatedError):
        decode_session_token("not-a-token", SECRET)


def test_token_with_a_non_uuid_subject_is_rejected() -> None:
    now = utc_now()
    payload = {"sub": "not-a-uuid", "iat": now, "exp": now + SESSION_TTL}
    token = jwt.encode(payload, SECRET, algorithm=SESSION_TOKEN_ALGORITHM)

    with pytest.raises(NotAuthenticatedError):
        decode_session_token(token, SECRET)


def test_token_without_expiry_is_rejected() -> None:
    payload = {"sub": str(uuid4()), "iat": utc_now()}
    token = jwt.encode(payload, SECRET, algorithm=SESSION_TOKEN_ALGORITHM)

    with pytest.raises(NotAuthenticatedError):
        decode_session_token(token, SECRET)
