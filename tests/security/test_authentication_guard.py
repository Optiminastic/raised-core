"""Every operation except the public ones needs a session of an active user (spec: Session).

Operations are read from the app, so routes added later are covered without editing this file.
A valid token is not enough: deactivated, invited, and unknown users are signed out on the next
request (Edge Case 11).
"""

from collections.abc import Callable
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.config import Settings
from app.core.security import create_session_token
from app.domain.enums import UserStatus
from tests.security.support import (
    Operation,
    api_operations,
    inventory_app,
    unclassified_routes,
    use_session_token,
)
from tests.support.factories import create_user

NOT_AUTHENTICATED = "not_authenticated"
# Operation -> why it may be called without a session.
PUBLIC_OPERATIONS = {
    ("GET", "/api/health"): "Liveness check for Render (spec: Public).",
    ("POST", "/api/auth/google"): "Exchanges a Google ID token for a session (spec: Public).",
    ("POST", "/api/auth/logout"): "Clears the cookie and must work without a session (spec).",
    ("GET", "/api/auth/login"): "Starts sign-in by redirecting to Optiminastic ID; a session is what it produces.",
    ("GET", "/api/auth/callback"): "Completes sign-in. Guarded by state + nonce + PKCE, not by a session.",
}
# Service-to-service, called by Optiminastic ID. Not public and not session
# protected: they answer to a shared secret, verified with a constant-time
# compare, and return 503 rather than an open door when it is unconfigured.
# Kept separate from PUBLIC_OPERATIONS so "public" keeps meaning "anyone".
# Their guard is covered by tests/api/test_internal_identity.py.
SECRET_GUARDED_OPERATIONS = {
    ("POST", "/api/internal/identity/deactivate"): "Offboarding fan-out (shared secret).",
    ("POST", "/api/internal/identity/reactivate"): "Reinstatement fan-out (shared secret).",
}
OPERATIONS = api_operations(inventory_app())
PROTECTED_OPERATIONS = [
    operation
    for operation in OPERATIONS
    if operation.signature not in PUBLIC_OPERATIONS
    and operation.signature not in SECRET_GUARDED_OPERATIONS
]
KNOWN_PROTECTED_OPERATIONS = {
    ("GET", "/api/auth/me"),
    ("GET", "/api/users"),
    ("PATCH", "/api/users/{user_id}"),
    ("GET", "/api/projects/{key}/members"),
    ("GET", "/api/tickets/{key}"),
    ("PUT", "/api/tickets/{key}/watch"),
    ("GET", "/api/tickets/{key}/history"),
}

TokenFactory = Callable[[Session, str], str]


def _token_for_status(status: UserStatus, *, has_signed_in: bool = True) -> TokenFactory:
    def build(db_session: Session, secret: str) -> str:
        user = create_user(db_session, status=status, has_signed_in=has_signed_in)
        return create_session_token(user.id, secret, utc_now())

    return build


def _token_for_unknown_user(_: Session, secret: str) -> str:
    return create_session_token(uuid4(), secret, utc_now())


INACTIVE_PRINCIPALS = {
    "deactivated": _token_for_status(UserStatus.DEACTIVATED),
    "invited_never_signed_in": _token_for_status(UserStatus.INVITED, has_signed_in=False),
    "unknown_user": _token_for_unknown_user,
}


def test_every_route_is_an_api_operation_or_the_generated_docs() -> None:
    assert unclassified_routes(inventory_app()) == []


def test_public_operations_exist() -> None:
    assert set(PUBLIC_OPERATIONS) <= {operation.signature for operation in OPERATIONS}


def test_inventory_lists_the_known_protected_operations() -> None:
    assert KNOWN_PROTECTED_OPERATIONS <= {operation.signature for operation in PROTECTED_OPERATIONS}


@pytest.mark.parametrize("operation", PROTECTED_OPERATIONS, ids=str)
def test_requires_a_session(client: TestClient, operation: Operation) -> None:
    response = client.request(operation.method, operation.url)

    assert response.status_code == 401
    assert response.json()["error"] == NOT_AUTHENTICATED


@pytest.mark.parametrize("principal", list(INACTIVE_PRINCIPALS))
@pytest.mark.parametrize("operation", PROTECTED_OPERATIONS, ids=str)
def test_rejects_a_valid_token_of_a_user_who_is_not_active(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    operation: Operation,
    principal: str,
) -> None:
    secret = settings.session_secret.get_secret_value()
    use_session_token(client, INACTIVE_PRINCIPALS[principal](db_session, secret))

    response = client.request(operation.method, operation.url)

    assert response.status_code == 401
    assert response.json()["error"] == NOT_AUTHENTICATED
