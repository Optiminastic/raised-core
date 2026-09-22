"""Authorization matrix for the M1 to M3 endpoints (spec: Permissions, Workflow).

Each row is one actor calling one endpoint, with the status the spec requires. Rows cover the
gaps left by the feature tests, which already check, for example, that a project lead cannot
create or rename projects, that another project's lead cannot add members or reassign, and that
the reporter cannot change the priority. Anonymous callers and deactivated users are rejected
on every route in test_authentication_guard.py.

World: AVR is led by `project_lead` with members `member`, `assignee`, and `removable_member`.
TNS is led by `other_lead`. `staff` and `reporter` belong to no project. AVR-1 is an open ticket
reported by `reporter` and assigned to `assignee`; AVR-2 is the same but resolved.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.domain.enums import TicketStatus
from app.models import User
from tests.support.factories import create_project, create_ticket, create_user, sign_in_as

FORBIDDEN = "forbidden"
FIRST_VERSION = 1


@dataclass(frozen=True)
class World:
    users: dict[str, User]

    def id_of(self, name: str) -> str:
        return str(self.users[name].id)


PathBuilder = Callable[[World], str]
BodyBuilder = Callable[[World], dict[str, Any] | None]


@dataclass(frozen=True)
class Case:
    actor: str
    method: str
    path: str | PathBuilder
    expected_status: int
    body: dict[str, Any] | BodyBuilder | None = field(default=None)

    def url(self, world: World) -> str:
        return self.path if isinstance(self.path, str) else self.path(world)

    def payload(self, world: World) -> dict[str, Any] | None:
        return self.body(world) if callable(self.body) else self.body

    @property
    def id(self) -> str:
        template = self.path if isinstance(self.path, str) else self.path.__doc__
        return f"{self.actor}-{self.method} {template}-{self.expected_status}"


def _path(template: str, **names: str) -> PathBuilder:
    """A path whose `{placeholder}` values are the ids of the named people."""

    def build(world: World) -> str:
        return template.format(**{key: world.id_of(name) for key, name in names.items()})

    build.__doc__ = template
    return build


def _versioned(**values: Any) -> dict[str, Any]:
    return {**values, "version": FIRST_VERSION}


INVITE = {"email": "new.person@optiminastic.com"}
GRANT_TECH_LEAD = _path("/api/users/{user_id}", user_id="staff")


def new_project_body(world: World) -> dict[str, Any]:
    return {"key": "SIG", "name": "Signal", "lead_id": world.id_of("member")}


REMOVE_MEMBER = _path("/api/projects/AVR/members/{user_id}", user_id="removable_member")


def assign_to_member_body(world: World) -> dict[str, Any]:
    return _versioned(assignee_id=world.id_of("member"))


OPEN_TICKET = "/api/tickets/AVR-1"
RESOLVED_TICKET = "/api/tickets/AVR-2"


def _transition(action: str, **extra: Any) -> dict[str, Any]:
    return _versioned(action=action, **extra)


CASES = [
    # Invite, deactivate, reactivate, grant or revoke tech lead: tech lead only.
    Case("project_lead", "POST", "/api/users", 403, INVITE),
    Case("other_lead", "POST", "/api/users", 403, INVITE),
    Case("tech_lead", "POST", "/api/users", 201, INVITE),
    Case("project_lead", "PATCH", GRANT_TECH_LEAD, 403, {"is_tech_lead": True}),
    Case("staff", "PATCH", _path("/api/users/{user_id}", user_id="staff"), 403,
         {"is_tech_lead": True}),
    Case("project_lead", "PATCH", _path("/api/users/{user_id}", user_id="member"), 403,
         {"status": "deactivated"}),
    Case("tech_lead", "PATCH", GRANT_TECH_LEAD, 200, {"is_tech_lead": True}),
    # Create, rename, archive a project, change its lead: tech lead only.
    Case("staff", "POST", "/api/projects", 403, new_project_body),
    Case("member", "POST", "/api/projects", 403, new_project_body),
    Case("staff", "PATCH", "/api/projects/AVR", 403, {"name": "Avora Pay"}),
    Case("member", "PATCH", "/api/projects/AVR", 403, {"archived": True}),
    Case("other_lead", "PATCH", "/api/projects/AVR", 403, {"name": "Avora Pay"}),
    Case("project_lead", "PATCH", "/api/projects/AVR", 403, {"archived": True}),
    Case("project_lead", "PATCH", "/api/projects/AVR", 403,
         lambda world: {"lead_id": world.id_of("member")}),
    # Add or remove project members: project lead and tech lead.
    Case("staff", "POST", "/api/projects/AVR/members", 403,
         lambda world: {"user_id": world.id_of("staff")}),
    Case("staff", "DELETE", REMOVE_MEMBER, 403),
    Case("member", "DELETE", _path("/api/projects/AVR/members/{user_id}", user_id="member"), 403),
    Case("other_lead", "DELETE", REMOVE_MEMBER, 403),
    Case("tech_lead", "DELETE", REMOVE_MEMBER, 204),
    # Edit title, description, type: reporter, assignee, project lead, tech lead.
    Case("assignee", "PATCH", OPEN_TICKET, 200, _versioned(title="Checkout crashes")),
    Case("project_lead", "PATCH", OPEN_TICKET, 200, _versioned(description="Steps")),
    Case("tech_lead", "PATCH", OPEN_TICKET, 200, _versioned(type="task")),
    # Change priority: assignee, project lead, tech lead.
    Case("staff", "PATCH", OPEN_TICKET, 403, _versioned(priority="urgent")),
    Case("member", "PATCH", OPEN_TICKET, 403, _versioned(priority="urgent")),
    Case("other_lead", "PATCH", OPEN_TICKET, 403, _versioned(priority="urgent")),
    # Assign: project lead (members only), tech lead.
    Case("staff", "PUT", f"{OPEN_TICKET}/assignee", 403, assign_to_member_body),
    Case("member", "PUT", f"{OPEN_TICKET}/assignee", 403, assign_to_member_body),
    # Start progress and resolve: assignee, project lead, tech lead.
    Case("staff", "POST", f"{OPEN_TICKET}/transitions", 403, _transition("start_progress")),
    Case("member", "POST", f"{OPEN_TICKET}/transitions", 403, _transition("start_progress")),
    Case("other_lead", "POST", f"{OPEN_TICKET}/transitions", 403, _transition("start_progress")),
    Case("project_lead", "POST", f"{OPEN_TICKET}/transitions", 200,
         _transition("start_progress")),
    Case("tech_lead", "POST", f"{OPEN_TICKET}/transitions", 200, _transition("start_progress")),
    Case("reporter", "POST", f"{OPEN_TICKET}/transitions", 403,
         _transition("resolve", resolution="fixed")),
    Case("member", "POST", f"{OPEN_TICKET}/transitions", 403,
         _transition("resolve", resolution="fixed")),
    Case("assignee", "POST", f"{OPEN_TICKET}/transitions", 200,
         _transition("resolve", resolution="fixed")),
    # Close from an unresolved status: project lead, tech lead.
    Case("reporter", "POST", f"{OPEN_TICKET}/transitions", 403,
         _transition("close", resolution="wont_fix")),
    Case("other_lead", "POST", f"{OPEN_TICKET}/transitions", 403,
         _transition("close", resolution="wont_fix")),
    # Close a resolved ticket: reporter, project lead, tech lead.
    Case("reporter", "POST", f"{RESOLVED_TICKET}/transitions", 200, _transition("close")),
    Case("assignee", "POST", f"{RESOLVED_TICKET}/transitions", 403, _transition("close")),
    Case("staff", "POST", f"{RESOLVED_TICKET}/transitions", 403, _transition("close")),
    # Reopen: reporter, project lead, tech lead.
    Case("assignee", "POST", f"{RESOLVED_TICKET}/transitions", 403,
         _transition("reopen", comment="Still broken")),
    Case("staff", "POST", f"{RESOLVED_TICKET}/transitions", 403,
         _transition("reopen", comment="Still broken")),
    Case("other_lead", "POST", f"{RESOLVED_TICKET}/transitions", 403,
         _transition("reopen", comment="Still broken")),
    Case("project_lead", "POST", f"{RESOLVED_TICKET}/transitions", 200,
         _transition("reopen", comment="Still broken")),
    # Delete a ticket: tech lead only.
    Case("staff", "DELETE", OPEN_TICKET, 403),
    Case("member", "DELETE", OPEN_TICKET, 403),
    Case("assignee", "DELETE", OPEN_TICKET, 403),
    Case("other_lead", "DELETE", OPEN_TICKET, 403),
    # Watch and unwatch: any active staff member.
    Case("other_lead", "PUT", f"{OPEN_TICKET}/watch", 204),
    Case("staff", "DELETE", f"{OPEN_TICKET}/watch", 204),
]


@pytest.fixture
def world(db_session: Session) -> World:
    names = [
        "tech_lead",
        "project_lead",
        "other_lead",
        "member",
        "assignee",
        "removable_member",
        "reporter",
        "staff",
    ]
    users = {
        name: create_user(db_session, display_name=name, is_tech_lead=name == "tech_lead")
        for name in names
    }
    avora = create_project(
        db_session,
        lead=users["project_lead"],
        key="AVR",
        name="Avora",
        members=[users["member"], users["assignee"], users["removable_member"]],
    )
    create_project(db_session, lead=users["other_lead"], key="TNS", name="Tensor")
    for status in (TicketStatus.OPEN, TicketStatus.RESOLVED):
        create_ticket(
            db_session,
            project=avora,
            reporter=users["reporter"],
            assignee=users["assignee"],
            status=status,
        )
    return World(users=users)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
def test_endpoint_allows_only_the_roles_in_the_spec(
    client: TestClient, settings: Settings, world: World, case: Case
) -> None:
    sign_in_as(client, settings, world.users[case.actor])

    response = client.request(case.method, case.url(world), json=case.payload(world))

    assert response.status_code == case.expected_status, response.text
    if case.expected_status == 403:
        assert response.json()["error"] == FORBIDDEN
