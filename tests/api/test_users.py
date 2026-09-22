from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from app.domain.enums import UserStatus
from app.models import User
from tests.support.factories import create_project, create_user, sign_in_as


@pytest.fixture
def tech_lead(client: TestClient, settings: Settings, db_session: Session) -> User:
    user = create_user(
        db_session,
        email="tech.lead@optiminastic.com",
        display_name="Tech Lead",
        is_tech_lead=True,
    )
    sign_in_as(client, settings, user)
    return user


@pytest.fixture
def member(client: TestClient, settings: Settings, db_session: Session) -> User:
    user = create_user(db_session, email="member@optiminastic.com", display_name="Member")
    sign_in_as(client, settings, user)
    return user


class TestListUsers:
    def test_requires_a_session(self, client: TestClient) -> None:
        assert client.get("/api/users").status_code == 401

    def test_returns_a_page_sorted_by_display_name(
        self, client: TestClient, member: User, db_session: Session
    ) -> None:
        create_user(db_session, display_name="Amy Backend")

        body = client.get("/api/users").json()

        assert body["total"] == 2
        assert body["page"] == 1
        assert body["page_size"] == DEFAULT_PAGE_SIZE
        assert [item["display_name"] for item in body["items"]] == ["Amy Backend", "Member"]

    def test_filters_by_search_and_status(
        self, client: TestClient, member: User, db_session: Session
    ) -> None:
        create_user(db_session, email="backend.dev@optiminastic.com", display_name="Backend Dev")
        create_user(
            db_session,
            email="later@optiminastic.com",
            display_name="Invited Person",
            status=UserStatus.INVITED,
        )

        by_search = client.get("/api/users", params={"q": "BACKEND"}).json()
        by_status = client.get("/api/users", params={"status": "invited"}).json()

        assert [item["email"] for item in by_search["items"]] == ["backend.dev@optiminastic.com"]
        assert [item["email"] for item in by_status["items"]] == ["later@optiminastic.com"]

    def test_filters_by_several_statuses(
        self, client: TestClient, member: User, db_session: Session
    ) -> None:
        create_user(db_session, email="invited@optiminastic.com", status=UserStatus.INVITED)
        create_user(db_session, email="gone@optiminastic.com", status=UserStatus.DEACTIVATED)

        body = client.get("/api/users", params={"status": ["active", "invited"]}).json()

        assert sorted(item["email"] for item in body["items"]) == [
            "invited@optiminastic.com",
            "member@optiminastic.com",
        ]
        assert body["total"] == 2

    def test_search_treats_wildcards_literally(
        self, client: TestClient, member: User, db_session: Session
    ) -> None:
        create_user(db_session, display_name="Percent % Name")

        body = client.get("/api/users", params={"q": "%"}).json()

        assert [item["display_name"] for item in body["items"]] == ["Percent % Name"]

    def test_paginates(self, client: TestClient, member: User, db_session: Session) -> None:
        create_user(db_session, display_name="Alpha")
        create_user(db_session, display_name="Bravo")

        body = client.get("/api/users", params={"page": 2, "page_size": 1}).json()

        assert body["total"] == 3
        assert body["page"] == 2
        assert [item["display_name"] for item in body["items"]] == ["Bravo"]

    def test_rejects_page_size_above_the_maximum(self, client: TestClient, member: User) -> None:
        response = client.get("/api/users", params={"page_size": MAX_PAGE_SIZE + 1})

        assert response.status_code == 422
        assert response.json()["fields"][0]["field"] == "page_size"


class TestInviteUser:
    def test_requires_the_tech_lead(self, client: TestClient, member: User) -> None:
        response = client.post("/api/users", json={"email": "new@optiminastic.com"})

        assert response.status_code == 403
        assert response.json()["error"] == "forbidden"

    def test_invites_with_a_default_display_name(self, client: TestClient, tech_lead: User) -> None:
        response = client.post("/api/users", json={"email": "New.Person@Optiminastic.com"})

        body = response.json()
        assert response.status_code == 201
        assert body["email"] == "new.person@optiminastic.com"
        assert body["display_name"] == "New Person"
        assert body["status"] == "invited"
        assert body["is_tech_lead"] is False
        assert body["last_login_at"] is None

    def test_uses_the_given_display_name(self, client: TestClient, tech_lead: User) -> None:
        response = client.post(
            "/api/users",
            json={"email": "custom@optiminastic.com", "display_name": "  Custom Name "},
        )

        assert response.json()["display_name"] == "Custom Name"

    def test_rejects_emails_outside_the_company_domain(
        self, client: TestClient, tech_lead: User
    ) -> None:
        response = client.post("/api/users", json={"email": "someone@gmail.com"})

        assert response.status_code == 422
        assert response.json()["fields"] == [
            {"field": "email", "message": "Email must be an @optiminastic.com address."}
        ]

    def test_rejects_duplicate_emails_case_insensitively(
        self, client: TestClient, tech_lead: User, db_session: Session
    ) -> None:
        create_user(db_session, email="taken@optiminastic.com")

        response = client.post("/api/users", json={"email": "TAKEN@optiminastic.com"})

        assert response.status_code == 409
        assert response.json()["error"] == "user_already_exists"


class TestUpdateUser:
    def test_requires_the_tech_lead(
        self, client: TestClient, member: User, db_session: Session
    ) -> None:
        other = create_user(db_session)

        response = client.patch(f"/api/users/{other.id}", json={"status": "deactivated"})

        assert response.status_code == 403

    def test_returns_404_for_an_unknown_user(self, client: TestClient, tech_lead: User) -> None:
        response = client.patch(f"/api/users/{uuid4()}", json={"status": "deactivated"})

        assert response.status_code == 404
        assert response.json() == {"error": "not_found", "detail": "User not found."}

    def test_deactivates_and_reactivates_a_user(
        self, client: TestClient, tech_lead: User, db_session: Session
    ) -> None:
        other = create_user(db_session)

        deactivated = client.patch(f"/api/users/{other.id}", json={"status": "deactivated"})
        reactivated = client.patch(f"/api/users/{other.id}", json={"status": "active"})

        assert deactivated.json()["status"] == "deactivated"
        assert reactivated.json()["status"] == "active"

    def test_reactivating_someone_who_never_signed_in_restores_invited(
        self, client: TestClient, tech_lead: User, db_session: Session
    ) -> None:
        other = create_user(db_session, status=UserStatus.DEACTIVATED, has_signed_in=False)

        response = client.patch(f"/api/users/{other.id}", json={"status": "active"})

        assert response.json()["status"] == "invited"

    def test_grants_and_revokes_tech_lead(
        self, client: TestClient, tech_lead: User, db_session: Session
    ) -> None:
        other = create_user(db_session)

        granted = client.patch(f"/api/users/{other.id}", json={"is_tech_lead": True})
        revoked = client.patch(f"/api/users/{other.id}", json={"is_tech_lead": False})

        assert granted.json()["is_tech_lead"] is True
        assert revoked.json()["is_tech_lead"] is False

    def test_last_active_tech_lead_cannot_revoke_their_role(
        self, client: TestClient, tech_lead: User
    ) -> None:
        response = client.patch(f"/api/users/{tech_lead.id}", json={"is_tech_lead": False})

        assert response.status_code == 409
        assert response.json()["error"] == "last_tech_lead"

    def test_tech_lead_can_revoke_their_role_while_another_remains(
        self, client: TestClient, tech_lead: User, db_session: Session
    ) -> None:
        create_user(db_session, is_tech_lead=True)

        response = client.patch(f"/api/users/{tech_lead.id}", json={"is_tech_lead": False})

        assert response.status_code == 200
        assert response.json()["is_tech_lead"] is False

    def test_cannot_deactivate_themselves(
        self, client: TestClient, tech_lead: User, db_session: Session
    ) -> None:
        create_user(db_session, is_tech_lead=True)

        response = client.patch(f"/api/users/{tech_lead.id}", json={"status": "deactivated"})

        assert response.status_code == 409
        assert response.json()["error"] == "cannot_deactivate_self"

    def test_cannot_deactivate_a_project_lead(
        self, client: TestClient, tech_lead: User, db_session: Session
    ) -> None:
        lead = create_user(db_session, display_name="Avora Lead")
        create_project(db_session, lead=lead, key="AVR", name="Avora")

        response = client.patch(f"/api/users/{lead.id}", json={"status": "deactivated"})

        assert response.status_code == 409
        assert response.json() == {
            "error": "user_is_project_lead",
            "detail": "Avora Lead leads AVR. Choose a new lead first.",
        }

    def test_cannot_deactivate_the_lead_of_an_archived_project(
        self, client: TestClient, tech_lead: User, db_session: Session
    ) -> None:
        lead = create_user(db_session, display_name="Circle Lead")
        create_project(db_session, lead=lead, key="TNS", name="Tensor")
        create_project(db_session, lead=lead, key="CIR", name="Circle", archived=True)

        response = client.patch(f"/api/users/{lead.id}", json={"status": "deactivated"})

        assert response.status_code == 409
        assert response.json()["detail"] == "Circle Lead leads CIR, TNS. Choose a new lead first."

    def test_project_members_who_do_not_lead_can_be_deactivated(
        self, client: TestClient, tech_lead: User, db_session: Session
    ) -> None:
        lead = create_user(db_session)
        developer = create_user(db_session)
        create_project(db_session, lead=lead, members=[developer])

        response = client.patch(f"/api/users/{developer.id}", json={"status": "deactivated"})

        assert response.status_code == 200

    def test_project_leads_can_still_change_tech_lead_role(
        self, client: TestClient, tech_lead: User, db_session: Session
    ) -> None:
        lead = create_user(db_session)
        create_project(db_session, lead=lead)

        response = client.patch(f"/api/users/{lead.id}", json={"is_tech_lead": True})

        assert response.status_code == 200

    def test_deactivating_an_already_deactivated_lead_is_allowed(
        self, client: TestClient, tech_lead: User, db_session: Session
    ) -> None:
        lead = create_user(db_session, status=UserStatus.DEACTIVATED)
        create_project(db_session, lead=lead)

        response = client.patch(f"/api/users/{lead.id}", json={"status": "deactivated"})

        assert response.status_code == 200

    @pytest.mark.parametrize(
        "payload",
        [{}, {"status": "invited"}, {"email": "changed@optiminastic.com"}],
    )
    def test_rejects_invalid_payloads(
        self,
        client: TestClient,
        tech_lead: User,
        db_session: Session,
        payload: dict[str, str],
    ) -> None:
        other = create_user(db_session)

        response = client.patch(f"/api/users/{other.id}", json=payload)

        assert response.status_code == 422
        assert response.json()["error"] == "validation_error"
