import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Project
from tests.support.factories import create_project, create_user


def test_new_project_starts_ticket_numbers_at_one(db_session: Session) -> None:
    project = create_project(db_session, lead=create_user(db_session))
    db_session.expire_all()

    loaded = db_session.get(Project, project.id)

    assert loaded is not None
    assert loaded.next_ticket_number == 1
    assert loaded.archived_at is None


def test_database_rejects_a_lowercase_key(db_session: Session) -> None:
    db_session.add(Project(key="avr", name="Avora", lead=create_user(db_session)))

    with pytest.raises(IntegrityError, match="ck_projects_key_format"):
        db_session.commit()


def test_database_rejects_a_name_that_differs_only_in_case(db_session: Session) -> None:
    lead = create_user(db_session)
    create_project(db_session, lead=lead, key="AVR", name="Avora")
    db_session.add(Project(key="AVR2", name="AVORA", lead=lead))

    with pytest.raises(IntegrityError, match="uq_projects_name_lower"):
        db_session.commit()


def test_database_rejects_a_duplicate_membership(db_session: Session) -> None:
    lead = create_user(db_session)
    project = create_project(db_session, lead=lead)

    with pytest.raises(IntegrityError, match="pk_project_members"):
        db_session.execute(
            text("INSERT INTO project_members (project_id, user_id) VALUES (:project, :user)"),
            {"project": project.id, "user": lead.id},
        )
