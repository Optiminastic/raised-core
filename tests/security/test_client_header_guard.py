"""CSRF defense: every state-changing request needs `X-Raise-Client: web` (spec: Defenses).

Operations are read from the app, so mutations added later are covered without editing this file.
No operation is exempt: the web app sends the header on every non-GET request, sign-in and
sign-out included. The requests carry a valid tech lead session, as a forged cross-site request
from a signed-in browser would.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import CLIENT_HEADER_NAME
from app.models import User
from tests.security.support import (
    MUTATING_METHODS,
    Operation,
    api_operations,
    inventory_app,
)
from tests.support.factories import create_user, sign_in_as

MISSING_CLIENT_HEADER = {
    "error": "forbidden",
    "detail": "Requests must come from the Raise web app.",
}
MUTATIONS = [
    operation
    for operation in api_operations(inventory_app())
    if operation.method in MUTATING_METHODS
]
# Add an operation here only with a written reason; none is exempt today.
HEADER_EXEMPT_OPERATIONS: frozenset[tuple[str, str]] = frozenset()
GUARDED_MUTATIONS = [
    operation for operation in MUTATIONS if operation.signature not in HEADER_EXEMPT_OPERATIONS
]
KNOWN_MUTATIONS = {
    ("POST", "/api/auth/google"),
    ("POST", "/api/auth/logout"),
    ("POST", "/api/users"),
    ("PATCH", "/api/projects/{key}"),
    ("DELETE", "/api/projects/{key}/members/{user_id}"),
    ("POST", "/api/tickets"),
    ("PUT", "/api/tickets/{key}/assignee"),
    ("POST", "/api/tickets/{key}/transitions"),
    ("DELETE", "/api/tickets/{key}"),
}
REPRESENTATIVE_MUTATION = Operation("POST", "/api/tickets")


@pytest.fixture
def signed_in_tech_lead(raw_client: TestClient, settings: Settings, db_session: Session) -> User:
    user = create_user(db_session, is_tech_lead=True)
    sign_in_as(raw_client, settings, user)
    return user


def test_inventory_lists_the_known_mutations() -> None:
    assert KNOWN_MUTATIONS <= {operation.signature for operation in MUTATIONS}


@pytest.mark.parametrize("operation", GUARDED_MUTATIONS, ids=str)
def test_mutation_without_the_client_header_is_forbidden(
    raw_client: TestClient, signed_in_tech_lead: User, operation: Operation
) -> None:
    response = raw_client.request(operation.method, operation.url)

    assert response.status_code == 403
    assert response.json() == MISSING_CLIENT_HEADER
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize("header_value", ["", "WEB", "mobile"], ids=repr)
def test_mutation_with_another_client_header_value_is_forbidden(
    raw_client: TestClient, signed_in_tech_lead: User, header_value: str
) -> None:
    response = raw_client.request(
        REPRESENTATIVE_MUTATION.method,
        REPRESENTATIVE_MUTATION.url,
        headers={CLIENT_HEADER_NAME: header_value},
    )

    assert response.status_code == 403
    assert response.json() == MISSING_CLIENT_HEADER


def test_reads_do_not_need_the_client_header(
    raw_client: TestClient, signed_in_tech_lead: User
) -> None:
    response = raw_client.get("/api/auth/me")

    assert response.status_code == 200
