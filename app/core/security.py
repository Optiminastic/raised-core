"""Session tokens: signed JWTs that identify a user for SESSION_TTL."""

from datetime import datetime
from uuid import UUID

import jwt

from app.core.constants import SESSION_TOKEN_ALGORITHM, SESSION_TTL
from app.core.errors import NotAuthenticatedError, SessionExpiredError

REQUIRED_CLAIMS = ["sub", "iat", "exp"]


def create_session_token(user_id: UUID, secret: str, now: datetime) -> str:
    payload = {"sub": str(user_id), "iat": now, "exp": now + SESSION_TTL}
    return jwt.encode(payload, secret, algorithm=SESSION_TOKEN_ALGORITHM)


def decode_session_token(token: str, secret: str) -> UUID:
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[SESSION_TOKEN_ALGORITHM],
            options={"require": REQUIRED_CLAIMS},
        )
    except jwt.ExpiredSignatureError as exc:
        raise SessionExpiredError() from exc
    except jwt.InvalidTokenError as exc:
        raise NotAuthenticatedError() from exc

    try:
        return UUID(str(payload["sub"]))
    except ValueError as exc:
        raise NotAuthenticatedError() from exc
