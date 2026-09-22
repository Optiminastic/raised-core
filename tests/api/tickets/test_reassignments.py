"""Tickets reacting to project and user changes: counts and automatic reassignment."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.enums import TicketStatus
from app.models import Project, ProjectMember, Ticket, User
from tests.api.tickets.conftest import SignIn
from tests.support.factories import create_project, create_ticket, create_user

S = TicketStatus


def ticket_state(client: TestClient, key: str) -> dict[str, Any]:
    body = client.get(f"/api/tickets/{key}").json()
    return {
        "assignee": body["assignee"]["display_name"],
        "version": body["version"],
        "watcher_count": body["watcher_count"],
    }


def last_history_entry(client: TestClient, key: str) -> dict[str, Any]:
    return client.get(f"/api/tickets/{key}/history").json()["items"][-1]


def tickets_by_status(
    session: Session, project: Project, assignee: User, statuses: list[TicketStatus]
) -> dict[TicketStatus, Ticket]:
    return {
        status: create_ticket(session, project=project, assignee=assignee, status=status)
        for status in statuses
    }


class TestOpenTicketCount:
    def test_counts_unresolved_tickets_that_are_not_deleted(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        avora: Project,
        tensor: Project,
        outsider: User,
    ) -> None:
        for status in [S.OPEN, S.IN_PROGRESS, S.REOPENED, S.RESOLVED, S.CLOSED]:
            create_ticket(db_session, project=avora, status=status)
        create_ticket(db_session, project=avora, deleted=True)
        sign_in(outsider)

        listed = client.get("/api/projects").json()["items"]
        detail = client.get("/api/projects/AVR").json()

        assert {item["key"]: item["open_ticket_count"] for item in listed} == {"AVR": 3, "TNS": 0}
        assert detail["open_ticket_count"] == 3


class TestProjectLeadChange:
    def test_only_open_tickets_of_the_old_lead_move_to_the_new_lead(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        avora: Project,
        avora_lead: User,
        developer: User,
        tech_lead: User,
    ) -> None:
        new_lead = create_user(db_session, display_name="New Lead")
        lead_tickets = tickets_by_status(
            db_session, avora, avora_lead, [S.OPEN, S.IN_PROGRESS, S.REOPENED, S.RESOLVED]
        )
        developer_ticket = create_ticket(db_session, project=avora, assignee=developer)
        sign_in(tech_lead)

        response = client.patch("/api/projects/AVR", json={"lead_id": str(new_lead.id)})

        assert response.status_code == 200
        moved = lead_tickets[S.OPEN].key
        assert ticket_state(client, moved) == {
            "assignee": "New Lead",
            "version": 2,
            "watcher_count": 1,
        }
        for status in [S.IN_PROGRESS, S.REOPENED, S.RESOLVED]:
            assert ticket_state(client, lead_tickets[status].key)["assignee"] == "Avora Lead"
        assert ticket_state(client, developer_ticket.key)["assignee"] == "Dev One"
        entry = last_history_entry(client, moved)
        assert (entry["field"], entry["actor"]) == ("assignee", None)
        assert entry["old_user"]["id"] == str(avora_lead.id)
        assert entry["new_user"]["id"] == str(new_lead.id)

    def test_tickets_of_other_projects_led_by_the_same_person_stay(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        avora: Project,
        avora_lead: User,
        developer: User,
        tech_lead: User,
    ) -> None:
        circle = create_project(db_session, lead=avora_lead, key="CIR", name="Circle")
        other = create_ticket(db_session, project=circle)
        sign_in(tech_lead)

        client.patch("/api/projects/AVR", json={"lead_id": str(developer.id)})

        assert ticket_state(client, other.key) == {
            "assignee": "Avora Lead",
            "version": 1,
            "watcher_count": 0,
        }

    def test_keeping_the_same_lead_moves_nothing(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        avora: Project,
        avora_lead: User,
        tech_lead: User,
    ) -> None:
        ticket = create_ticket(db_session, project=avora)
        sign_in(tech_lead)

        client.patch("/api/projects/AVR", json={"lead_id": str(avora_lead.id)})

        assert ticket_state(client, ticket.key)["version"] == 1

    def test_archived_project_tickets_follow_a_lead_change(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        avora_lead: User,
        developer: User,
        tech_lead: User,
    ) -> None:
        circle = create_project(
            db_session,
            lead=avora_lead,
            key="CIR",
            name="Circle",
            members=[developer],
            archived=True,
        )
        ticket = create_ticket(db_session, project=circle)
        sign_in(tech_lead)

        client.patch("/api/projects/CIR", json={"lead_id": str(developer.id)})

        assert ticket_state(client, ticket.key)["assignee"] == "Dev One"


class TestMemberRemoval:
    def test_unresolved_tickets_of_the_removed_member_return_to_the_lead(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        avora: Project,
        tensor: Project,
        avora_lead: User,
        developer: User,
    ) -> None:
        developer_tickets = tickets_by_status(
            db_session,
            avora,
            developer,
            [S.OPEN, S.IN_PROGRESS, S.REOPENED, S.RESOLVED, S.CLOSED],
        )
        tensor_ticket = create_ticket(db_session, project=tensor, assignee=developer)
        sign_in(avora_lead)

        response = client.delete(f"/api/projects/AVR/members/{developer.id}")

        assert response.status_code == 204
        for status in [S.OPEN, S.IN_PROGRESS, S.REOPENED]:
            assert ticket_state(client, developer_tickets[status].key) == {
                "assignee": "Avora Lead",
                "version": 2,
                "watcher_count": 1,
            }
        for status in [S.RESOLVED, S.CLOSED]:
            assert ticket_state(client, developer_tickets[status].key)["assignee"] == "Dev One"
        assert ticket_state(client, tensor_ticket.key)["assignee"] == "Dev One"
        entry = last_history_entry(client, developer_tickets[S.OPEN].key)
        assert (entry["field"], entry["actor"], entry["new_value"]) == (
            "assignee",
            None,
            str(avora_lead.id),
        )


class TestUserDeactivation:
    def test_unresolved_tickets_move_to_each_project_lead_and_memberships_end(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        avora: Project,
        tensor: Project,
        developer: User,
        tech_lead: User,
    ) -> None:
        db_session.add(ProjectMember(project=tensor, user=developer))
        avora_ticket = create_ticket(
            db_session, project=avora, assignee=developer, status=S.IN_PROGRESS
        )
        tensor_ticket = create_ticket(db_session, project=tensor, assignee=developer)
        resolved = create_ticket(db_session, project=avora, assignee=developer, status=S.RESOLVED)
        sign_in(tech_lead)

        response = client.patch(f"/api/users/{developer.id}", json={"status": "deactivated"})

        assert response.status_code == 200
        assert ticket_state(client, avora_ticket.key)["assignee"] == "Avora Lead"
        assert ticket_state(client, tensor_ticket.key)["assignee"] == "Tensor Lead"
        assert ticket_state(client, resolved.key)["assignee"] == "Dev One"
        assert last_history_entry(client, tensor_ticket.key)["actor"] is None
        for key in ["AVR", "TNS"]:
            members = client.get(f"/api/projects/{key}/members").json()["items"]
            assert str(developer.id) not in {item["user"]["id"] for item in members}

    def test_blocked_deactivation_moves_nothing(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        avora: Project,
        avora_lead: User,
        tech_lead: User,
    ) -> None:
        ticket = create_ticket(db_session, project=avora)
        sign_in(tech_lead)

        response = client.patch(f"/api/users/{avora_lead.id}", json={"status": "deactivated"})

        assert response.status_code == 409
        assert ticket_state(client, ticket.key)["version"] == 1


@pytest.mark.parametrize("status", [S.OPEN, S.RESOLVED])
def test_tech_lead_assigning_a_non_member_is_enough_to_work_the_ticket(
    client: TestClient,
    db_session: Session,
    sign_in: SignIn,
    avora: Project,
    outsider: User,
    tech_lead: User,
    status: TicketStatus,
) -> None:
    ticket = create_ticket(db_session, project=avora, status=status)
    sign_in(tech_lead)
    client.put(
        f"/api/tickets/{ticket.key}/assignee",
        json={"assignee_id": str(outsider.id), "version": 1},
    )
    sign_in(outsider)

    body = client.get(f"/api/tickets/{ticket.key}").json()

    assert body["assignee"]["id"] == str(outsider.id)
    assert body["permissions"]["can_change_priority"] is True
