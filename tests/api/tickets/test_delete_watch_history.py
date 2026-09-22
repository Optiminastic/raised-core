from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import HistoryField
from app.models import Project, TicketHistory, User
from tests.api.tickets.conftest import CreateTicket, SignIn
from tests.support.factories import create_project, create_ticket

HISTORY_ENTRY_FIELDS = {
    "id",
    "field",
    "old_value",
    "new_value",
    "actor",
    "old_user",
    "new_user",
    "created_at",
}


@pytest.fixture
def ticket(create_ticket_as: CreateTicket, avora: Project, reporter: User) -> dict[str, Any]:
    return create_ticket_as(reporter)


class TestDelete:
    def test_tech_lead_soft_deletes_a_ticket(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        ticket: dict[str, Any],
        tech_lead: User,
    ) -> None:
        sign_in(tech_lead)

        response = client.delete("/api/tickets/AVR-1")

        assert response.status_code == 204
        assert response.content == b""
        assert client.get("/api/tickets/AVR-1").status_code == 404
        assert client.get("/api/tickets").json()["total"] == 0
        entry = db_session.scalars(
            select(TicketHistory).where(TicketHistory.field == HistoryField.DELETED)
        ).one()
        assert entry.actor_id == tech_lead.id

    @pytest.mark.parametrize("viewer", ["avora_lead", "reporter"])
    def test_only_the_tech_lead_deletes(
        self,
        request: pytest.FixtureRequest,
        client: TestClient,
        sign_in: SignIn,
        ticket: dict[str, Any],
        viewer: str,
    ) -> None:
        sign_in(request.getfixturevalue(viewer))

        response = client.delete("/api/tickets/AVR-1")

        assert response.status_code == 403
        assert response.json() == {
            "error": "forbidden",
            "detail": "Only the tech lead can delete tickets.",
        }

    def test_deleting_twice_is_not_found(
        self, client: TestClient, sign_in: SignIn, ticket: dict[str, Any], tech_lead: User
    ) -> None:
        sign_in(tech_lead)
        client.delete("/api/tickets/AVR-1")

        assert client.delete("/api/tickets/AVR-1").status_code == 404

    def test_archived_project_tickets_cannot_be_deleted(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        avora_lead: User,
        tech_lead: User,
    ) -> None:
        circle = create_project(
            db_session, lead=avora_lead, key="CIR", name="Circle", archived=True
        )
        create_ticket(db_session, project=circle)
        sign_in(tech_lead)

        response = client.delete("/api/tickets/CIR-1")

        assert response.status_code == 409
        assert response.json()["error"] == "project_archived"


class TestWatch:
    def test_watching_and_unwatching_are_idempotent(
        self, client: TestClient, sign_in: SignIn, ticket: dict[str, Any], outsider: User
    ) -> None:
        sign_in(outsider)

        watched = [client.put("/api/tickets/avr-1/watch").status_code for _ in range(2)]
        while_watching = client.get("/api/tickets/AVR-1").json()
        listed = client.get("/api/tickets", params={"watching": True}).json()["total"]
        unwatched = [client.delete("/api/tickets/AVR-1/watch").status_code for _ in range(2)]
        after = client.get("/api/tickets/AVR-1").json()

        assert watched == [204, 204]
        assert (while_watching["is_watching"], while_watching["watcher_count"]) == (True, 3)
        assert listed == 1
        assert unwatched == [204, 204]
        assert (after["is_watching"], after["watcher_count"]) == (False, 2)

    def test_watching_does_not_change_the_version(
        self, client: TestClient, sign_in: SignIn, ticket: dict[str, Any], outsider: User
    ) -> None:
        sign_in(outsider)
        client.put("/api/tickets/AVR-1/watch")

        assert client.get("/api/tickets/AVR-1").json()["version"] == 1

    def test_archived_project_tickets_can_be_watched(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        avora_lead: User,
        outsider: User,
    ) -> None:
        circle = create_project(
            db_session, lead=avora_lead, key="CIR", name="Circle", archived=True
        )
        create_ticket(db_session, project=circle)
        sign_in(outsider)

        assert client.put("/api/tickets/CIR-1/watch").status_code == 204

    def test_deleted_tickets_cannot_be_watched(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        avora: Project,
        outsider: User,
    ) -> None:
        deleted = create_ticket(db_session, project=avora, deleted=True)
        sign_in(outsider)

        assert client.put(f"/api/tickets/{deleted.key}/watch").status_code == 404
        assert client.delete(f"/api/tickets/{deleted.key}/watch").status_code == 404

    def test_requires_a_session(self, client: TestClient, ticket: dict[str, Any]) -> None:
        client.cookies.clear()

        assert client.put("/api/tickets/AVR-1/watch").status_code == 401


class TestHistory:
    def test_lists_entries_oldest_first_with_user_summaries(
        self,
        client: TestClient,
        sign_in: SignIn,
        ticket: dict[str, Any],
        avora_lead: User,
        developer: User,
        outsider: User,
    ) -> None:
        sign_in(avora_lead)
        client.patch("/api/tickets/AVR-1", json={"priority": "urgent", "version": 1})
        client.put(
            "/api/tickets/AVR-1/assignee", json={"assignee_id": str(developer.id), "version": 2}
        )
        sign_in(outsider)

        body = client.get("/api/tickets/avr-1/history").json()

        assert body["total"] == 4
        assert [item["field"] for item in body["items"]] == [
            "created",
            "assignee",
            "priority",
            "assignee",
        ]
        created, _, priority, assignee = body["items"]
        assert set(created) == HISTORY_ENTRY_FIELDS
        assert created["created_at"].endswith("Z")
        assert (priority["old_user"], priority["new_user"]) == (None, None)
        assert assignee["actor"]["display_name"] == "Avora Lead"
        assert assignee["old_user"]["id"] == str(avora_lead.id)
        assert assignee["new_user"]["id"] == str(developer.id)

    def test_paginates(
        self, client: TestClient, sign_in: SignIn, ticket: dict[str, Any], outsider: User
    ) -> None:
        sign_in(outsider)

        body = client.get("/api/tickets/AVR-1/history", params={"page": 2, "page_size": 1}).json()

        assert (body["total"], body["page"], body["page_size"]) == (2, 2, 1)
        assert [item["field"] for item in body["items"]] == ["assignee"]

    def test_deleted_ticket_history_is_not_found(
        self, client: TestClient, sign_in: SignIn, ticket: dict[str, Any], tech_lead: User
    ) -> None:
        sign_in(tech_lead)
        client.delete("/api/tickets/AVR-1")

        assert client.get("/api/tickets/AVR-1/history").status_code == 404
