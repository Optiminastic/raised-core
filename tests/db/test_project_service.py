"""Service behavior that the HTTP tests cannot reach: lost races and query counts."""

from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.core.errors import AlreadyProjectMemberError, ConflictError
from app.domain.enums import TicketStatus
from app.repositories.project_repository import ProjectRepository
from app.services.project_service import ProjectService
from tests.support.factories import create_project, create_ticket, create_user
from tests.support.queries import recorded_selects


def test_create_project_reports_a_conflict_when_a_concurrent_create_wins(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    tech_lead = create_user(db_session, is_tech_lead=True)
    lead = create_user(db_session)
    create_project(db_session, lead=lead, key="AVR", name="Avora")
    monkeypatch.setattr(ProjectRepository, "key_exists", lambda _self, _key: False)

    with pytest.raises(ConflictError) as exc_info:
        ProjectService(db_session).create_project(
            actor=tech_lead, key="AVR", name="Avora Two", description=None, lead_id=lead.id
        )

    assert exc_info.value.code == "conflict"
    assert exc_info.value.detail == "A project with this key or name already exists."


def test_add_member_reports_already_member_when_a_concurrent_add_wins(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    lead = create_user(db_session)
    developer = create_user(db_session)
    create_project(db_session, lead=lead, key="AVR", name="Avora", members=[developer])
    db_session.expunge_all()
    monkeypatch.setattr(ProjectRepository, "get_member", lambda _self, _project_id, _user_id: None)

    with pytest.raises(AlreadyProjectMemberError):
        ProjectService(db_session).add_member(actor=lead, key="AVR", user_id=developer.id)


def test_listing_projects_uses_a_fixed_number_of_queries(db_session: Session) -> None:
    viewer = create_user(db_session)
    for _ in range(3):
        lead = create_user(db_session)
        project = create_project(db_session, lead=lead, members=[create_user(db_session)])
        for status in (TicketStatus.OPEN, TicketStatus.CLOSED):
            create_ticket(db_session, project=project, status=status)
    db_session.expunge_all()

    with recorded_selects(db_session) as statements:
        projects, total = ProjectService(db_session).list_projects(
            actor=viewer, include_archived=False, page=1, page_size=10
        )
        lead_names = [details.project.lead.display_name for details in projects]

    assert total == 3
    assert len(lead_names) == 3
    assert [details.member_count for details in projects] == [2, 2, 2]
    assert [details.open_ticket_count for details in projects] == [1, 1, 1]
    # count, page, member counts, open ticket counts
    assert len(statements) == 4


def test_listing_members_uses_a_fixed_number_of_queries(db_session: Session) -> None:
    lead = create_user(db_session)
    members = [create_user(db_session) for _ in range(3)]
    create_project(db_session, lead=lead, key="AVR", name="Avora", members=members)
    db_session.expunge_all()

    with recorded_selects(db_session) as statements:
        listed, total = ProjectService(db_session).list_members(key="AVR", page=1, page_size=10)
        user_ids: list[UUID] = [details.user.id for details in listed]

    assert total == 4
    assert len(user_ids) == 4
    assert len(statements) == 3
