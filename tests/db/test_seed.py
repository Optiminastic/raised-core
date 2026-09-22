"""The development seed: creates missing demo data and never changes what already exists."""

from collections.abc import Iterator

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from app import seed
from app.core.config import AppEnv, Settings
from app.domain.enums import UserStatus
from app.models import Project, ProjectMember, User
from app.seed import Outcome, SeedRefusedError, seed_demo_data
from tests.support.factories import create_project, create_user

DEMO_EMAILS = {
    "avora.lead@optiminastic.com",
    "tensor.lead@optiminastic.com",
    "circle.lead@optiminastic.com",
    "signalor.lead@optiminastic.com",
    "projecto2.lead@optiminastic.com",
    "developer.one@optiminastic.com",
    "developer.two@optiminastic.com",
}
DEMO_PROJECT_NAMES = {
    "AVR": "Avora",
    "TNS": "Tensor",
    "CIR": "Circle",
    "SIG": "Signalor",
    "PO2": "ProjectO2",
}
EXPECTED_MEMBERS = {
    "AVR": {"avora.lead@optiminastic.com", "developer.one@optiminastic.com"},
    "TNS": {"tensor.lead@optiminastic.com", "developer.one@optiminastic.com"},
    "CIR": {"circle.lead@optiminastic.com", "developer.two@optiminastic.com"},
    "SIG": {"signalor.lead@optiminastic.com", "developer.two@optiminastic.com"},
    "PO2": {"projecto2.lead@optiminastic.com"},
}
MEMBERSHIP_COUNT = sum(len(emails) - 1 for emails in EXPECTED_MEMBERS.values())
CREATED_ON_EMPTY_DATABASE = len(DEMO_EMAILS) + len(DEMO_PROJECT_NAMES) + MEMBERSHIP_COUNT
WRITE_PREFIXES = ("UPDATE", "DELETE")


@pytest.fixture
def dev_settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"app_env": AppEnv.DEVELOPMENT})


@pytest.fixture
def write_statements(db_session: Session) -> Iterator[list[str]]:
    """Collects every UPDATE and DELETE sent on the test connection."""
    statements: list[str] = []
    connection = db_session.connection()

    def record(_conn: object, _cursor: object, statement: str, *_args: object) -> None:
        if statement.lstrip().upper().startswith(WRITE_PREFIXES):
            statements.append(statement)

    event.listen(connection, "before_cursor_execute", record)
    yield statements
    event.remove(connection, "before_cursor_execute", record)


def count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


def member_emails(session: Session, key: str) -> set[str]:
    emails = session.scalars(
        select(User.email)
        .join(ProjectMember, ProjectMember.user_id == User.id)
        .join(Project, Project.id == ProjectMember.project_id)
        .where(Project.key == key)
    ).all()
    return set(emails)


def project_by_key(session: Session, key: str) -> Project:
    project = session.scalar(select(Project).where(Project.key == key))
    assert project is not None
    return project


def test_creates_demo_users_projects_and_memberships_on_an_empty_database(
    db_session: Session, dev_settings: Settings
) -> None:
    report = seed_demo_data(db_session, dev_settings)

    users = db_session.scalars(select(User)).all()
    assert {user.email for user in users} == DEMO_EMAILS
    assert all(user.status is UserStatus.INVITED for user in users)
    assert not any(user.is_tech_lead for user in users)
    for key, name in DEMO_PROJECT_NAMES.items():
        project = project_by_key(db_session, key)
        assert project.name == name
        assert project.lead.email == f"{name.lower()}.lead@optiminastic.com"
        assert project.archived_at is None
        assert member_emails(db_session, key) == EXPECTED_MEMBERS[key]
    assert report.count(Outcome.CREATED) == CREATED_ON_EMPTY_DATABASE
    assert report.count(Outcome.SKIPPED) == 0


def test_every_demo_developer_joins_two_projects(
    db_session: Session, dev_settings: Settings
) -> None:
    seed_demo_data(db_session, dev_settings)

    for email in ("developer.one@optiminastic.com", "developer.two@optiminastic.com"):
        joined = [key for key in DEMO_PROJECT_NAMES if email in member_emails(db_session, key)]
        assert len(joined) == 2


def test_second_run_creates_nothing(
    db_session: Session, dev_settings: Settings, write_statements: list[str]
) -> None:
    seed_demo_data(db_session, dev_settings)
    counts_after_first_run = (
        count(db_session, User),
        count(db_session, Project),
        count(db_session, ProjectMember),
    )
    write_statements.clear()

    report = seed_demo_data(db_session, dev_settings)

    assert report.count(Outcome.CREATED) == 0
    assert report.count(Outcome.SKIPPED) == len(DEMO_EMAILS) + len(DEMO_PROJECT_NAMES)
    assert counts_after_first_run == (
        count(db_session, User),
        count(db_session, Project),
        count(db_session, ProjectMember),
    )
    assert write_statements == []


def test_leaves_existing_users_and_projects_untouched(
    db_session: Session, dev_settings: Settings, write_statements: list[str]
) -> None:
    tech_lead = create_user(
        db_session, email="tech3@optiminastic.com", display_name="Tech Three", is_tech_lead=True
    )
    avora_lead = create_user(
        db_session, email="avora.lead@optiminastic.com", display_name="Real Avora Lead"
    )
    avora = create_project(db_session, lead=tech_lead, key="AVR", name="Avora Platform")
    avora.description = "The real Avora project."
    db_session.commit()
    user_snapshot = {
        user.id: (user.email, user.display_name, user.status, user.is_tech_lead, user.google_sub)
        for user in (tech_lead, avora_lead)
    }
    write_statements.clear()

    report = seed_demo_data(db_session, dev_settings)
    db_session.expire_all()

    assert write_statements == []
    for user_id, snapshot in user_snapshot.items():
        user = db_session.get(User, user_id)
        assert user is not None
        assert (
            user.email,
            user.display_name,
            user.status,
            user.is_tech_lead,
            user.google_sub,
        ) == snapshot
    avora = project_by_key(db_session, "AVR")
    assert (avora.name, avora.lead_id, avora.description) == (
        "Avora Platform",
        tech_lead.id,
        "The real Avora project.",
    )
    assert member_emails(db_session, "AVR") == {"tech3@optiminastic.com"}
    assert report.labels(Outcome.SKIPPED) == [
        "avora.lead@optiminastic.com",
        "AVR Avora",
    ]
    assert member_emails(db_session, "TNS") == EXPECTED_MEMBERS["TNS"]


def test_skips_a_project_whose_demo_lead_is_deactivated(
    db_session: Session, dev_settings: Settings
) -> None:
    create_user(db_session, email="tensor.lead@optiminastic.com", status=UserStatus.DEACTIVATED)

    report = seed_demo_data(db_session, dev_settings)

    assert db_session.scalar(select(Project).where(Project.key == "TNS")) is None
    skipped = report.entries_with(Outcome.SKIPPED)
    assert [(entry.label, entry.reason) for entry in skipped] == [
        ("tensor.lead@optiminastic.com", "A user with this email already exists."),
        ("TNS Tensor", "This user is deactivated."),
    ]


def test_skips_a_project_whose_name_is_taken_by_another_key(
    db_session: Session, dev_settings: Settings
) -> None:
    owner = create_user(db_session)
    create_project(db_session, lead=owner, key="AVORA", name="Avora")

    report = seed_demo_data(db_session, dev_settings)

    assert db_session.scalar(select(Project).where(Project.key == "AVR")) is None
    assert [(entry.label, entry.reason) for entry in report.entries_with(Outcome.SKIPPED)] == [
        ("AVR Avora", "A project with this name already exists.")
    ]


@pytest.mark.parametrize("app_env", [AppEnv.TEST, AppEnv.PRODUCTION])
def test_refuses_outside_development(
    db_session: Session, settings: Settings, app_env: AppEnv
) -> None:
    other_settings = settings.model_copy(update={"app_env": app_env})

    with pytest.raises(SeedRefusedError, match="APP_ENV=development"):
        seed_demo_data(db_session, other_settings)

    assert count(db_session, User) == 0
    assert count(db_session, Project) == 0


def test_command_refuses_before_connecting_to_the_database(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    production = settings.model_copy(update={"app_env": AppEnv.PRODUCTION})
    monkeypatch.setattr(seed, "get_settings", lambda: production)

    def fail_to_connect(_url: str) -> None:
        raise AssertionError("the seed must not connect outside development")

    monkeypatch.setattr(seed, "Database", fail_to_connect)

    exit_code = seed.main()

    assert exit_code != 0
    assert "APP_ENV=development" in capsys.readouterr().err
