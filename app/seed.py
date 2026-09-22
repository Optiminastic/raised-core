"""Development-only demo data. Run from backend/: python -m app.seed

Creates demo teammates (as invited users) and the five company projects when they are missing.
It never updates or deletes anything, so it is safe to run repeatedly against a development
database that already holds real accounts and projects.

Every step is its own function that goes through the regular services, so the same rules apply
as in the API. Later milestones (for example sample tickets) add another step to
`seed_demo_data`.
"""

import sys
from dataclasses import dataclass, field
from enum import StrEnum

from sqlalchemy.orm import Session

from app.core.config import AppEnv, Settings, get_settings
from app.core.errors import AppError
from app.db.database import Database
from app.models import User
from app.repositories.project_repository import ProjectRepository
from app.repositories.user_repository import UserRepository
from app.services.project_service import ProjectService
from app.services.user_service import UserService

EXIT_OK = 0
EXIT_REFUSED = 1

USER_KIND = "user"
PROJECT_KIND = "project"
MEMBERSHIP_KIND = "member"

AVORA_LEAD = "avora.lead@optiminastic.com"
TENSOR_LEAD = "tensor.lead@optiminastic.com"
CIRCLE_LEAD = "circle.lead@optiminastic.com"
SIGNALOR_LEAD = "signalor.lead@optiminastic.com"
PROJECTO2_LEAD = "projecto2.lead@optiminastic.com"
DEVELOPER_ONE = "developer.one@optiminastic.com"
DEVELOPER_TWO = "developer.two@optiminastic.com"

# Display names come from the regular invite rule ("avora.lead" becomes "Avora Lead").
DEMO_USER_EMAILS = (
    AVORA_LEAD,
    TENSOR_LEAD,
    CIRCLE_LEAD,
    SIGNALOR_LEAD,
    PROJECTO2_LEAD,
    DEVELOPER_ONE,
    DEVELOPER_TWO,
)


@dataclass(frozen=True)
class DemoProject:
    key: str
    name: str
    description: str
    lead_email: str
    member_emails: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        return f"{self.key} {self.name}"


DEMO_PROJECTS = (
    DemoProject("AVR", "Avora", "Demo project for Avora.", AVORA_LEAD, (DEVELOPER_ONE,)),
    DemoProject("TNS", "Tensor", "Demo project for Tensor.", TENSOR_LEAD, (DEVELOPER_ONE,)),
    DemoProject("CIR", "Circle", "Demo project for Circle.", CIRCLE_LEAD, (DEVELOPER_TWO,)),
    DemoProject("SIG", "Signalor", "Demo project for Signalor.", SIGNALOR_LEAD, (DEVELOPER_TWO,)),
    DemoProject("PO2", "ProjectO2", "Demo project for ProjectO2.", PROJECTO2_LEAD),
)

PROJECT_EXISTS_REASON = "A project with this key already exists; it is left unchanged."
MISSING_USER_REASON = "The user does not exist."


class SeedRefusedError(Exception):
    """The seed only runs against a development environment."""


class Outcome(StrEnum):
    CREATED = "created"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class SeedEntry:
    kind: str
    label: str
    outcome: Outcome
    reason: str | None = None


@dataclass
class SeedReport:
    entries: list[SeedEntry] = field(default_factory=list)

    def created(self, kind: str, label: str) -> None:
        self.entries.append(SeedEntry(kind, label, Outcome.CREATED))

    def skipped(self, kind: str, label: str, reason: str) -> None:
        self.entries.append(SeedEntry(kind, label, Outcome.SKIPPED, reason))

    def entries_with(self, outcome: Outcome) -> list[SeedEntry]:
        return [entry for entry in self.entries if entry.outcome is outcome]

    def labels(self, outcome: Outcome) -> list[str]:
        return [entry.label for entry in self.entries_with(outcome)]

    def count(self, outcome: Outcome) -> int:
        return len(self.entries_with(outcome))

    def summary_lines(self) -> list[str]:
        lines = [_format_entry(entry) for entry in self.entries]
        created = self.count(Outcome.CREATED)
        skipped = self.count(Outcome.SKIPPED)
        lines.append(f"Created {created}, skipped {skipped}.")
        return lines


def ensure_development(app_env: AppEnv) -> None:
    if app_env != AppEnv.DEVELOPMENT:
        raise SeedRefusedError(
            f"Refusing to seed: APP_ENV is '{app_env}'. "
            "The demo seed only runs with APP_ENV=development."
        )


def seed_demo_data(session: Session, settings: Settings) -> SeedReport:
    """Create missing demo data. Existing users, projects, and members are never changed."""
    ensure_development(settings.app_env)
    report = SeedReport()
    seed_demo_users(session, settings, report)
    seed_demo_projects(session, report)
    return report


def seed_demo_users(session: Session, settings: Settings, report: SeedReport) -> None:
    users = UserService(session, settings)
    for email in DEMO_USER_EMAILS:
        try:
            users.invite_user(email=email, display_name=None)
        except AppError as error:
            report.skipped(USER_KIND, email, _reason(error))
            continue
        report.created(USER_KIND, email)


def seed_demo_projects(session: Session, report: SeedReport) -> None:
    """Create each missing project; members are added only to projects created in this run."""
    service = ProjectService(session)
    projects = ProjectRepository(session)
    users = UserRepository(session)
    for demo in DEMO_PROJECTS:
        if projects.key_exists(demo.key):
            report.skipped(PROJECT_KIND, demo.label, PROJECT_EXISTS_REASON)
            continue
        lead = users.get_by_email(demo.lead_email)
        if lead is None:
            report.skipped(PROJECT_KIND, demo.label, MISSING_USER_REASON)
            continue
        try:
            # The service leaves authorization to the route; the actor only shapes the returned
            # permission flags, which the seed does not use.
            service.create_project(
                actor=lead,
                key=demo.key,
                name=demo.name,
                description=demo.description,
                lead_id=lead.id,
            )
        except AppError as error:
            report.skipped(PROJECT_KIND, demo.label, _reason(error))
            continue
        report.created(PROJECT_KIND, demo.label)
        _add_demo_members(service, users, demo, lead, report)


def _add_demo_members(
    service: ProjectService,
    users: UserRepository,
    demo: DemoProject,
    lead: User,
    report: SeedReport,
) -> None:
    for email in demo.member_emails:
        label = f"{email} in {demo.key}"
        member = users.get_by_email(email)
        if member is None:
            report.skipped(MEMBERSHIP_KIND, label, MISSING_USER_REASON)
            continue
        try:
            service.add_member(actor=lead, key=demo.key, user_id=member.id)
        except AppError as error:
            report.skipped(MEMBERSHIP_KIND, label, _reason(error))
            continue
        report.created(MEMBERSHIP_KIND, label)


def _reason(error: AppError) -> str:
    if error.fields:
        return " ".join(item.message for item in error.fields)
    return error.detail


def _format_entry(entry: SeedEntry) -> str:
    line = f"{entry.outcome:<8} {entry.kind:<8} {entry.label}"
    if entry.reason:
        line = f"{line} ({entry.reason})"
    return line


def main() -> int:
    settings = get_settings()
    try:
        ensure_development(settings.app_env)
    except SeedRefusedError as error:
        print(error, file=sys.stderr)
        return EXIT_REFUSED

    database = Database(settings.database_url)
    try:
        with database.session() as session:
            report = seed_demo_data(session, settings)
    finally:
        database.dispose()

    print("\n".join(report.summary_lines()))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
