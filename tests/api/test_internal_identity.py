"""The offboarding fan-out from Optiminastic ID.

This endpoint is what actually revokes access. Disabling somebody in the
identity provider only stops them starting a NEW session; the cookie Raise
already issued lives 24 hours regardless.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.enums import UserStatus
from app.models import User
from app.repositories.project_repository import ProjectRepository
from tests.api.conftest import INTERNAL_SECRET
from tests.support.factories import create_project, create_user

DEACTIVATE = "/api/internal/identity/deactivate"
REACTIVATE = "/api/internal/identity/reactivate"
HEADER = "X-Internal-Secret"


def auth() -> dict[str, str]:
    return {HEADER: INTERNAL_SECRET}


class TestSecretGuard:
    def test_without_the_header_it_is_refused(
        self, oidc_app_client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        response = oidc_app_client.post(DEACTIVATE, json={"email": user.email})
        assert response.status_code == 403
        db_session.refresh(user)
        assert user.status == UserStatus.ACTIVE

    def test_a_wrong_secret_is_refused(
        self, oidc_app_client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        response = oidc_app_client.post(
            DEACTIVATE, json={"email": user.email}, headers={HEADER: "not-the-secret"}
        )
        assert response.status_code == 403

    def test_unconfigured_secret_closes_the_door_rather_than_opening_it(
        self, client: TestClient, db_session: Session
    ) -> None:
        """The default fixture leaves internal_api_secret unset. That must mean
        503, never 'no check needed'."""
        user = create_user(db_session)
        response = client.post(DEACTIVATE, json={"email": user.email})
        assert response.status_code == 503
        db_session.refresh(user)
        assert user.status == UserStatus.ACTIVE


class TestDeactivate:
    def test_revokes_access_immediately(
        self, oidc_app_client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        response = oidc_app_client.post(DEACTIVATE, json={"email": user.email}, headers=auth())
        assert response.status_code == 200
        db_session.refresh(user)
        assert user.status == UserStatus.DEACTIVATED

    def test_prefers_identity_id_over_email(
        self, oidc_app_client: TestClient, db_session: Session
    ) -> None:
        """Email is the fallback for unbound users; the immutable key wins when
        both are supplied, so a recycled address cannot offboard the wrong person."""
        target = create_user(db_session, email="bound@optiminastic.com")
        target.identity_id = "8f2a4c1e-0000-4000-8000-0000000000aa"
        other = create_user(db_session, email="other@optiminastic.com")
        db_session.flush()

        oidc_app_client.post(
            DEACTIVATE,
            json={"email": other.email, "identity_id": str(target.identity_id)},
            headers=auth(),
        )

        db_session.refresh(target)
        db_session.refresh(other)
        assert target.status == UserStatus.DEACTIVATED
        assert other.status == UserStatus.ACTIVE

    def test_is_idempotent(self, oidc_app_client: TestClient, db_session: Session) -> None:
        """The fan-out may be replayed. Replaying it must be harmless."""
        user = create_user(db_session)
        first = oidc_app_client.post(DEACTIVATE, json={"email": user.email}, headers=auth())
        second = oidc_app_client.post(DEACTIVATE, json={"email": user.email}, headers=auth())
        assert first.status_code == second.status_code == 200

    def test_unknown_person_is_not_found(self, oidc_app_client: TestClient) -> None:
        response = oidc_app_client.post(
            DEACTIVATE, json={"email": "nobody@optiminastic.com"}, headers=auth()
        )
        assert response.status_code == 404

    def test_the_last_tech_lead_is_refused_loudly(
        self, oidc_app_client: TestClient, db_session: Session
    ) -> None:
        """Raise needs a tech lead. Failing loudly beats half-offboarding
        someone: a 409 gets looked at, a silent skip leaves them with access
        while every dashboard says they are gone."""
        lead = create_user(db_session, is_tech_lead=True)
        db_session.flush()

        response = oidc_app_client.post(DEACTIVATE, json={"email": lead.email}, headers=auth())

        assert response.status_code == 409
        db_session.refresh(lead)
        assert lead.status == UserStatus.ACTIVE

    def test_a_project_lead_is_refused(
        self, oidc_app_client: TestClient, db_session: Session
    ) -> None:
        lead = create_user(db_session)
        create_project(db_session, lead=lead)
        db_session.flush()

        response = oidc_app_client.post(DEACTIVATE, json={"email": lead.email}, headers=auth())

        assert response.status_code == 409
        db_session.refresh(lead)
        assert lead.status == UserStatus.ACTIVE


class TestReactivate:
    def test_restores_sign_in(self, oidc_app_client: TestClient, db_session: Session) -> None:
        user = create_user(db_session, status=UserStatus.DEACTIVATED)
        response = oidc_app_client.post(REACTIVATE, json={"email": user.email}, headers=auth())
        assert response.status_code == 200
        db_session.refresh(user)
        assert user.status != UserStatus.DEACTIVATED

    def test_does_not_restore_project_memberships(
        self, oidc_app_client: TestClient, db_session: Session
    ) -> None:
        """Access came back; the work did not. Memberships released at
        offboarding were given away deliberately and may have moved on."""
        member = create_user(db_session)
        lead = create_user(db_session, is_tech_lead=True)
        project = create_project(db_session, lead=lead)
        projects = ProjectRepository(db_session)
        projects.add_member(project, member)
        db_session.flush()
        assert projects.get_member(project.id, member.id) is not None

        oidc_app_client.post(DEACTIVATE, json={"email": member.email}, headers=auth())
        oidc_app_client.post(REACTIVATE, json={"email": member.email}, headers=auth())

        db_session.refresh(member)
        assert member.status != UserStatus.DEACTIVATED
        assert projects.get_member(project.id, member.id) is None


class TestNotForBrowsers:
    @pytest.mark.parametrize("path", [DEACTIVATE, REACTIVATE])
    def test_a_normal_user_session_grants_nothing(
        self, oidc_app_client: TestClient, db_session: Session, path: str
    ) -> None:
        """A signed-in employee is still not allowed to offboard anybody: this
        endpoint answers to the shared secret alone."""
        from app.core.config import Settings
        from tests.support.factories import sign_in_as

        actor = create_user(db_session, is_tech_lead=True)
        settings: Settings = oidc_app_client.app.state.settings  # type: ignore[attr-defined]
        sign_in_as(oidc_app_client, settings, actor)
        victim = create_user(db_session)

        response = oidc_app_client.post(path, json={"email": victim.email})

        assert response.status_code == 403
        db_session.refresh(victim)
        assert victim.status == UserStatus.ACTIVE
