"""People and projects shared by the ticket API tests.

AVR (Avora) is led by `avora_lead` with `developer` as a member; TNS (Tensor) is led by
`tensor_lead`. `reporter` and `outsider` are staff members outside both projects.
"""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import Project, User
from tests.support.factories import create_project, create_user, sign_in_as

SignIn = Callable[[User], None]
CreateTicket = Callable[..., dict[str, Any]]

USER_SUMMARY_FIELDS = {"id", "email", "display_name", "avatar_url", "status"}
TICKET_SUMMARY_FIELDS = {
    "id",
    "key",
    "project",
    "title",
    "type",
    "priority",
    "status",
    "resolution",
    "reporter",
    "assignee",
    "created_at",
    "updated_at",
    "resolved_at",
}
TICKET_DETAIL_FIELDS = TICKET_SUMMARY_FIELDS | {
    "description",
    "watcher_count",
    "is_watching",
    "comment_count",
    "attachment_count",
    "version",
    "closed_at",
    "permissions",
}
NO_PERMISSIONS = {
    "can_edit": False,
    "can_change_priority": False,
    "can_assign": False,
    "can_comment": False,
    "can_attach": False,
    "can_delete": False,
    "transitions": [],
}


@pytest.fixture
def sign_in(client: TestClient, settings: Settings) -> SignIn:
    def sign_in_user(user: User) -> None:
        sign_in_as(client, settings, user)

    return sign_in_user


@pytest.fixture
def tech_lead(db_session: Session) -> User:
    return create_user(
        db_session, email="tech.lead@optiminastic.com", display_name="Tech Lead", is_tech_lead=True
    )


@pytest.fixture
def avora_lead(db_session: Session) -> User:
    return create_user(db_session, email="avora.lead@optiminastic.com", display_name="Avora Lead")


@pytest.fixture
def tensor_lead(db_session: Session) -> User:
    return create_user(db_session, email="tensor.lead@optiminastic.com", display_name="Tensor Lead")


@pytest.fixture
def developer(db_session: Session) -> User:
    return create_user(db_session, email="dev.one@optiminastic.com", display_name="Dev One")


@pytest.fixture
def reporter(db_session: Session) -> User:
    return create_user(db_session, email="reporter@optiminastic.com", display_name="Reporter")


@pytest.fixture
def outsider(db_session: Session) -> User:
    return create_user(db_session, email="outsider@optiminastic.com", display_name="Outsider")


@pytest.fixture
def avora(db_session: Session, avora_lead: User, developer: User) -> Project:
    return create_project(db_session, lead=avora_lead, key="AVR", name="Avora", members=[developer])


@pytest.fixture
def tensor(db_session: Session, tensor_lead: User) -> Project:
    return create_project(db_session, lead=tensor_lead, key="TNS", name="Tensor")


def ticket_payload(**overrides: Any) -> dict[str, Any]:
    return {
        "project_key": "AVR",
        "title": "Payment page crashes on submit",
        "description": "Steps to reproduce:\n1. Open checkout\n2. Click Pay",
        "type": "bug",
        "priority": "high",
        **overrides,
    }


@pytest.fixture
def create_ticket_as(client: TestClient, sign_in: SignIn) -> CreateTicket:
    """Signs in as `user`, creates a ticket through the API, and returns the detail body."""

    def create(user: User, **overrides: Any) -> dict[str, Any]:
        sign_in(user)
        response = client.post("/api/tickets", json=ticket_payload(**overrides))
        assert response.status_code == 201, response.json()
        return response.json()

    return create
