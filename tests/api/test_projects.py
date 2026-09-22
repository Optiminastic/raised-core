from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import PROJECT_DESCRIPTION_MAX_LENGTH, PROJECT_NAME_MAX_LENGTH
from app.domain.enums import UserStatus
from app.domain.projects import PROJECT_KEY_FORMAT_MESSAGE
from app.models import Project, User
from tests.support.factories import create_project, create_user, sign_in_as

SignIn = Callable[[User], None]

USER_SUMMARY_FIELDS = {"id", "email", "display_name", "avatar_url", "status"}
MANAGE_MEMBERS_FORBIDDEN = {
    "error": "forbidden",
    "detail": "Only the project lead or the tech lead can manage members.",
}
PROJECT_ARCHIVED_ERROR = "project_archived"


@pytest.fixture
def sign_in(client: TestClient, settings: Settings) -> SignIn:
    def sign_in_user(user: User) -> None:
        sign_in_as(client, settings, user)

    return sign_in_user


@pytest.fixture
def tech_lead(db_session: Session) -> User:
    return create_user(
        db_session,
        email="tech.lead@optiminastic.com",
        display_name="Tech Lead",
        is_tech_lead=True,
    )


@pytest.fixture
def avora_lead(db_session: Session) -> User:
    return create_user(db_session, email="avora.lead@optiminastic.com", display_name="Avora Lead")


@pytest.fixture
def developer(db_session: Session) -> User:
    return create_user(db_session, email="dev.one@optiminastic.com", display_name="Dev One")


@pytest.fixture
def outsider(db_session: Session) -> User:
    return create_user(db_session, email="outsider@optiminastic.com", display_name="Outsider")


@pytest.fixture
def avora(db_session: Session, avora_lead: User, developer: User) -> Project:
    return create_project(db_session, lead=avora_lead, key="AVR", name="Avora", members=[developer])


def create_payload(lead: User, **overrides: Any) -> dict[str, Any]:
    return {"key": "SIG", "name": "Signal", "lead_id": str(lead.id), **overrides}


def member_flags(client: TestClient, key: str) -> dict[str, bool]:
    body = client.get(f"/api/projects/{key}/members").json()
    return {item["user"]["display_name"]: item["is_lead"] for item in body["items"]}


class TestListProjects:
    def test_requires_a_session(self, client: TestClient) -> None:
        assert client.get("/api/projects").status_code == 401

    def test_lists_active_projects_sorted_by_name_with_lead_and_member_count(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        avora: Project,
        developer: User,
        outsider: User,
    ) -> None:
        tensor_lead = create_user(db_session, display_name="Tensor Lead")
        create_project(db_session, lead=tensor_lead, key="TNS", name="tensor")
        create_project(db_session, lead=tensor_lead, key="CIR", name="Circle", archived=True)
        sign_in(outsider)

        body = client.get("/api/projects").json()

        assert body["total"] == 2
        assert [item["key"] for item in body["items"]] == ["AVR", "TNS"]
        first = body["items"][0]
        assert set(first["lead"]) == USER_SUMMARY_FIELDS
        assert first["lead"]["display_name"] == "Avora Lead"
        assert [item["member_count"] for item in body["items"]] == [2, 1]
        assert first["description"] is None
        assert first["archived_at"] is None
        assert first["created_at"].endswith("Z")
        assert first["updated_at"].endswith("Z")

    def test_includes_archived_projects_on_request(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        avora: Project,
        developer: User,
    ) -> None:
        create_project(db_session, lead=developer, key="CIR", name="Circle", archived=True)
        sign_in(developer)

        body = client.get("/api/projects", params={"include_archived": True}).json()

        assert [item["key"] for item in body["items"]] == ["AVR", "CIR"]
        assert body["items"][1]["archived_at"].endswith("Z")

    def test_paginates(
        self, client: TestClient, db_session: Session, sign_in: SignIn, developer: User
    ) -> None:
        for key, name in [("AAA", "Alpha"), ("BBB", "Bravo"), ("CCC", "Charlie")]:
            create_project(db_session, lead=developer, key=key, name=name)
        sign_in(developer)

        body = client.get("/api/projects", params={"page": 2, "page_size": 1}).json()

        assert body["total"] == 3
        assert body["page"] == 2
        assert [item["name"] for item in body["items"]] == ["Bravo"]

    @pytest.mark.parametrize(
        ("viewer", "expected"),
        [
            ("developer", {"can_edit": False, "can_manage_members": False}),
            ("avora_lead", {"can_edit": False, "can_manage_members": True}),
            ("tech_lead", {"can_edit": True, "can_manage_members": True}),
        ],
    )
    def test_permissions_depend_on_the_viewer(
        self,
        request: pytest.FixtureRequest,
        client: TestClient,
        sign_in: SignIn,
        avora: Project,
        viewer: str,
        expected: dict[str, bool],
    ) -> None:
        sign_in(request.getfixturevalue(viewer))

        body = client.get("/api/projects").json()

        assert body["items"][0]["permissions"] == expected


class TestGetProject:
    def test_finds_the_project_by_key_ignoring_case(
        self, client: TestClient, sign_in: SignIn, avora: Project, outsider: User
    ) -> None:
        sign_in(outsider)

        response = client.get("/api/projects/avr")

        assert response.status_code == 200
        assert response.json()["key"] == "AVR"
        assert response.json()["member_count"] == 2

    def test_returns_404_for_an_unknown_key(
        self, client: TestClient, sign_in: SignIn, outsider: User
    ) -> None:
        sign_in(outsider)

        response = client.get("/api/projects/NOPE")

        assert response.status_code == 404
        assert response.json() == {"error": "not_found", "detail": "Project not found."}


class TestCreateProject:
    def test_requires_the_tech_lead(
        self, client: TestClient, sign_in: SignIn, avora_lead: User
    ) -> None:
        sign_in(avora_lead)

        response = client.post("/api/projects", json=create_payload(avora_lead))

        assert response.status_code == 403
        assert response.json()["error"] == "forbidden"

    def test_creates_a_project_whose_lead_is_the_only_member(
        self, client: TestClient, sign_in: SignIn, tech_lead: User, avora_lead: User
    ) -> None:
        sign_in(tech_lead)

        response = client.post(
            "/api/projects",
            json=create_payload(avora_lead, key=" sig ", name="  Signal  ", description="   "),
        )

        body = response.json()
        assert response.status_code == 201
        assert body["key"] == "SIG"
        assert body["name"] == "Signal"
        assert body["description"] is None
        assert body["lead"]["id"] == str(avora_lead.id)
        assert body["member_count"] == 1
        assert body["permissions"] == {"can_edit": True, "can_manage_members": True}
        assert member_flags(client, "SIG") == {"Avora Lead": True}

    def test_invited_user_can_lead(
        self, client: TestClient, db_session: Session, sign_in: SignIn, tech_lead: User
    ) -> None:
        invited = create_user(db_session, status=UserStatus.INVITED)
        sign_in(tech_lead)

        response = client.post("/api/projects", json=create_payload(invited))

        assert response.status_code == 201
        assert response.json()["lead"]["status"] == "invited"

    @pytest.mark.parametrize("key", ["A", "1AB", "AB-C"])
    def test_rejects_badly_formatted_keys(
        self, client: TestClient, sign_in: SignIn, tech_lead: User, avora_lead: User, key: str
    ) -> None:
        sign_in(tech_lead)

        response = client.post("/api/projects", json=create_payload(avora_lead, key=key))

        assert response.status_code == 422
        assert response.json()["fields"] == [
            {"field": "key", "message": PROJECT_KEY_FORMAT_MESSAGE}
        ]

    def test_rejects_a_taken_key(
        self, client: TestClient, sign_in: SignIn, tech_lead: User, avora: Project, avora_lead: User
    ) -> None:
        sign_in(tech_lead)

        response = client.post("/api/projects", json=create_payload(avora_lead, key="avr"))

        assert response.status_code == 409
        assert response.json() == {
            "error": "project_key_taken",
            "detail": "A project with this key already exists.",
        }

    def test_rejects_a_name_taken_ignoring_case(
        self, client: TestClient, sign_in: SignIn, tech_lead: User, avora: Project, avora_lead: User
    ) -> None:
        sign_in(tech_lead)

        response = client.post("/api/projects", json=create_payload(avora_lead, name="AVORA"))

        assert response.status_code == 409
        assert response.json() == {
            "error": "project_name_taken",
            "detail": "A project with this name already exists.",
        }

    def test_rejects_an_unknown_lead(
        self, client: TestClient, sign_in: SignIn, tech_lead: User
    ) -> None:
        sign_in(tech_lead)

        response = client.post(
            "/api/projects", json={"key": "SIG", "name": "Signal", "lead_id": str(uuid4())}
        )

        assert response.status_code == 422
        assert response.json()["fields"] == [{"field": "lead_id", "message": "User not found."}]

    def test_rejects_a_deactivated_lead(
        self, client: TestClient, db_session: Session, sign_in: SignIn, tech_lead: User
    ) -> None:
        deactivated = create_user(db_session, status=UserStatus.DEACTIVATED)
        sign_in(tech_lead)

        response = client.post("/api/projects", json=create_payload(deactivated))

        assert response.status_code == 422
        assert response.json()["fields"] == [
            {"field": "lead_id", "message": "This user is deactivated."}
        ]

    @pytest.mark.parametrize(
        "overrides",
        [
            {"name": "   "},
            {"name": "N" * (PROJECT_NAME_MAX_LENGTH + 1)},
            {"description": "D" * (PROJECT_DESCRIPTION_MAX_LENGTH + 1)},
            {"archived": True},
        ],
    )
    def test_rejects_invalid_payloads(
        self,
        client: TestClient,
        sign_in: SignIn,
        tech_lead: User,
        avora_lead: User,
        overrides: dict[str, Any],
    ) -> None:
        sign_in(tech_lead)

        response = client.post("/api/projects", json=create_payload(avora_lead, **overrides))

        assert response.status_code == 422
        assert response.json()["error"] == "validation_error"


class TestUpdateProject:
    def test_requires_the_tech_lead(
        self, client: TestClient, sign_in: SignIn, avora: Project, avora_lead: User
    ) -> None:
        sign_in(avora_lead)

        response = client.patch("/api/projects/AVR", json={"name": "Avora Pay"})

        assert response.status_code == 403

    def test_returns_404_for_an_unknown_project(
        self, client: TestClient, sign_in: SignIn, tech_lead: User
    ) -> None:
        sign_in(tech_lead)

        response = client.patch("/api/projects/NOPE", json={"name": "Nope"})

        assert response.status_code == 404

    def test_sets_and_clears_the_description_and_renames(
        self, client: TestClient, sign_in: SignIn, tech_lead: User, avora: Project
    ) -> None:
        sign_in(tech_lead)

        described = client.patch("/api/projects/avr", json={"description": "  Payments  "})
        renamed = client.patch(
            "/api/projects/AVR", json={"name": " Avora Pay ", "description": None}
        )

        assert described.json()["description"] == "Payments"
        assert renamed.status_code == 200
        assert renamed.json()["name"] == "Avora Pay"
        assert renamed.json()["description"] is None

    def test_keeps_the_description_when_it_is_not_sent(
        self, client: TestClient, sign_in: SignIn, tech_lead: User, avora: Project
    ) -> None:
        sign_in(tech_lead)
        client.patch("/api/projects/AVR", json={"description": "Payments"})

        response = client.patch("/api/projects/AVR", json={"name": "Avora Pay"})

        assert response.json()["description"] == "Payments"

    def test_rejects_a_name_taken_by_another_project(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        tech_lead: User,
        avora: Project,
        developer: User,
    ) -> None:
        create_project(db_session, lead=developer, key="TNS", name="Tensor")
        sign_in(tech_lead)

        response = client.patch("/api/projects/AVR", json={"name": "tensor"})

        assert response.status_code == 409
        assert response.json()["error"] == "project_name_taken"

    def test_allows_changing_the_case_of_its_own_name(
        self, client: TestClient, sign_in: SignIn, tech_lead: User, avora: Project
    ) -> None:
        sign_in(tech_lead)

        response = client.patch("/api/projects/AVR", json={"name": "AVORA"})

        assert response.status_code == 200
        assert response.json()["name"] == "AVORA"

    def test_changing_the_lead_adds_the_new_lead_as_a_member(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        tech_lead: User,
        avora: Project,
    ) -> None:
        new_lead = create_user(db_session, display_name="New Lead")
        sign_in(tech_lead)

        response = client.patch("/api/projects/AVR", json={"lead_id": str(new_lead.id)})

        assert response.status_code == 200
        assert response.json()["lead"]["id"] == str(new_lead.id)
        assert response.json()["member_count"] == 3
        assert member_flags(client, "AVR") == {
            "Avora Lead": False,
            "Dev One": False,
            "New Lead": True,
        }

    def test_promoting_an_existing_member_keeps_the_member_count(
        self, client: TestClient, sign_in: SignIn, tech_lead: User, avora: Project, developer: User
    ) -> None:
        sign_in(tech_lead)

        response = client.patch("/api/projects/AVR", json={"lead_id": str(developer.id)})

        assert response.json()["member_count"] == 2
        assert member_flags(client, "AVR") == {"Avora Lead": False, "Dev One": True}

    def test_rejects_a_deactivated_new_lead(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        tech_lead: User,
        avora: Project,
    ) -> None:
        deactivated = create_user(db_session, status=UserStatus.DEACTIVATED)
        sign_in(tech_lead)

        response = client.patch("/api/projects/AVR", json={"lead_id": str(deactivated.id)})

        assert response.status_code == 422
        assert response.json()["fields"] == [
            {"field": "lead_id", "message": "This user is deactivated."}
        ]

    def test_archives_and_restores(
        self, client: TestClient, sign_in: SignIn, tech_lead: User, avora: Project
    ) -> None:
        sign_in(tech_lead)

        archived = client.patch("/api/projects/AVR", json={"archived": True})
        hidden = client.get("/api/projects").json()
        restored = client.patch("/api/projects/AVR", json={"archived": False})
        visible = client.get("/api/projects").json()

        assert archived.json()["archived_at"].endswith("Z")
        assert hidden["total"] == 0
        assert restored.json()["archived_at"] is None
        assert [item["key"] for item in visible["items"]] == ["AVR"]

    def test_edits_an_archived_project(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        tech_lead: User,
        developer: User,
    ) -> None:
        create_project(db_session, lead=developer, key="CIR", name="Circle", archived=True)
        sign_in(tech_lead)

        response = client.patch("/api/projects/CIR", json={"name": "Circle Legacy"})

        assert response.status_code == 200
        assert response.json()["name"] == "Circle Legacy"
        assert response.json()["archived_at"] is not None

    @pytest.mark.parametrize("payload", [{}, {"key": "NEW"}, {"name": ""}])
    def test_rejects_invalid_payloads(
        self,
        client: TestClient,
        sign_in: SignIn,
        tech_lead: User,
        avora: Project,
        payload: dict[str, str],
    ) -> None:
        sign_in(tech_lead)

        response = client.patch("/api/projects/AVR", json=payload)

        assert response.status_code == 422
        assert response.json()["error"] == "validation_error"


class TestListMembers:
    def test_any_staff_member_lists_members_in_name_order(
        self, client: TestClient, sign_in: SignIn, avora: Project, avora_lead: User, outsider: User
    ) -> None:
        sign_in(outsider)

        response = client.get("/api/projects/avr/members")

        body = response.json()
        assert response.status_code == 200
        assert body["total"] == 2
        assert [item["user"]["display_name"] for item in body["items"]] == [
            "Avora Lead",
            "Dev One",
        ]
        assert [item["is_lead"] for item in body["items"]] == [True, False]
        assert set(body["items"][0]["user"]) == USER_SUMMARY_FIELDS
        assert body["items"][0]["user"]["id"] == str(avora_lead.id)
        assert body["items"][0]["added_at"].endswith("Z")

    def test_paginates(
        self, client: TestClient, sign_in: SignIn, avora: Project, outsider: User
    ) -> None:
        sign_in(outsider)

        body = client.get("/api/projects/AVR/members", params={"page": 2, "page_size": 1}).json()

        assert body["total"] == 2
        assert [item["user"]["display_name"] for item in body["items"]] == ["Dev One"]

    def test_returns_404_for_an_unknown_project(
        self, client: TestClient, sign_in: SignIn, outsider: User
    ) -> None:
        sign_in(outsider)

        assert client.get("/api/projects/NOPE/members").status_code == 404


class TestAddMember:
    def test_project_lead_adds_a_member(
        self, client: TestClient, sign_in: SignIn, avora: Project, avora_lead: User, outsider: User
    ) -> None:
        sign_in(avora_lead)

        response = client.post("/api/projects/AVR/members", json={"user_id": str(outsider.id)})

        body = response.json()
        assert response.status_code == 201
        assert body["user"]["id"] == str(outsider.id)
        assert body["is_lead"] is False
        assert body["added_at"].endswith("Z")
        assert client.get("/api/projects/AVR/members").json()["total"] == 3

    def test_tech_lead_adds_a_member(
        self, client: TestClient, sign_in: SignIn, avora: Project, tech_lead: User, outsider: User
    ) -> None:
        sign_in(tech_lead)

        response = client.post("/api/projects/AVR/members", json={"user_id": str(outsider.id)})

        assert response.status_code == 201

    def test_other_members_cannot_add_members(
        self, client: TestClient, sign_in: SignIn, avora: Project, developer: User, outsider: User
    ) -> None:
        sign_in(developer)

        response = client.post("/api/projects/AVR/members", json={"user_id": str(outsider.id)})

        assert response.status_code == 403
        assert response.json() == MANAGE_MEMBERS_FORBIDDEN

    def test_lead_of_another_project_cannot_add_members(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        avora: Project,
        outsider: User,
    ) -> None:
        tensor_lead = create_user(db_session, display_name="Tensor Lead")
        create_project(db_session, lead=tensor_lead, key="TNS", name="Tensor")
        sign_in(tensor_lead)

        response = client.post("/api/projects/AVR/members", json={"user_id": str(outsider.id)})

        assert response.status_code == 403
        assert response.json() == MANAGE_MEMBERS_FORBIDDEN

    def test_rejects_an_existing_member(
        self, client: TestClient, sign_in: SignIn, avora: Project, avora_lead: User, developer: User
    ) -> None:
        sign_in(avora_lead)

        response = client.post("/api/projects/AVR/members", json={"user_id": str(developer.id)})

        assert response.status_code == 409
        assert response.json() == {
            "error": "already_project_member",
            "detail": "This user is already a member of the project.",
        }

    def test_rejects_an_unknown_user(
        self, client: TestClient, sign_in: SignIn, avora: Project, avora_lead: User
    ) -> None:
        sign_in(avora_lead)

        response = client.post("/api/projects/AVR/members", json={"user_id": str(uuid4())})

        assert response.status_code == 422
        assert response.json()["fields"] == [{"field": "user_id", "message": "User not found."}]

    def test_rejects_a_deactivated_user(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        avora: Project,
        avora_lead: User,
    ) -> None:
        deactivated = create_user(db_session, status=UserStatus.DEACTIVATED)
        sign_in(avora_lead)

        response = client.post("/api/projects/AVR/members", json={"user_id": str(deactivated.id)})

        assert response.status_code == 422
        assert response.json()["fields"] == [
            {"field": "user_id", "message": "This user is deactivated."}
        ]

    def test_rejects_changes_to_an_archived_project(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        tech_lead: User,
        developer: User,
        outsider: User,
    ) -> None:
        create_project(db_session, lead=developer, key="CIR", name="Circle", archived=True)
        sign_in(tech_lead)

        response = client.post("/api/projects/CIR/members", json={"user_id": str(outsider.id)})

        assert response.status_code == 409
        assert response.json()["error"] == PROJECT_ARCHIVED_ERROR
        assert response.json()["detail"] == "This project is archived. Restore it first."

    def test_rejects_unknown_fields(
        self, client: TestClient, sign_in: SignIn, avora: Project, avora_lead: User, outsider: User
    ) -> None:
        sign_in(avora_lead)

        response = client.post(
            "/api/projects/AVR/members", json={"user_id": str(outsider.id), "is_lead": True}
        )

        assert response.status_code == 422


class TestRemoveMember:
    def test_project_lead_removes_a_member(
        self, client: TestClient, sign_in: SignIn, avora: Project, avora_lead: User, developer: User
    ) -> None:
        sign_in(avora_lead)

        response = client.delete(f"/api/projects/AVR/members/{developer.id}")

        assert response.status_code == 204
        assert response.content == b""
        assert member_flags(client, "AVR") == {"Avora Lead": True}

    def test_other_members_cannot_remove_members(
        self, client: TestClient, sign_in: SignIn, avora: Project, avora_lead: User, developer: User
    ) -> None:
        sign_in(developer)

        response = client.delete(f"/api/projects/AVR/members/{avora_lead.id}")

        assert response.status_code == 403
        assert response.json() == MANAGE_MEMBERS_FORBIDDEN

    def test_cannot_remove_the_project_lead(
        self, client: TestClient, sign_in: SignIn, avora: Project, tech_lead: User, avora_lead: User
    ) -> None:
        sign_in(tech_lead)

        response = client.delete(f"/api/projects/AVR/members/{avora_lead.id}")

        assert response.status_code == 409
        assert response.json() == {
            "error": "cannot_remove_project_lead",
            "detail": "The project lead cannot be removed. Choose a new lead first.",
        }

    def test_returns_404_for_a_non_member(
        self, client: TestClient, sign_in: SignIn, avora: Project, avora_lead: User, outsider: User
    ) -> None:
        sign_in(avora_lead)

        response = client.delete(f"/api/projects/AVR/members/{outsider.id}")

        assert response.status_code == 404
        assert response.json() == {
            "error": "not_found",
            "detail": "This user is not a member of the project.",
        }

    def test_rejects_changes_to_an_archived_project(
        self,
        client: TestClient,
        db_session: Session,
        sign_in: SignIn,
        tech_lead: User,
        developer: User,
        outsider: User,
    ) -> None:
        create_project(
            db_session, lead=developer, key="CIR", name="Circle", members=[outsider], archived=True
        )
        sign_in(tech_lead)

        response = client.delete(f"/api/projects/CIR/members/{outsider.id}")

        assert response.status_code == 409
        assert response.json()["error"] == PROJECT_ARCHIVED_ERROR
