import itertools
from collections.abc import Iterable

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.config import Settings
from app.core.constants import SESSION_COOKIE_NAME
from app.core.security import create_session_token
from app.domain.enums import (
    TicketPriority,
    TicketResolution,
    TicketStatus,
    TicketType,
    UserStatus,
)
from app.models import Project, ProjectMember, Ticket, TicketWatcher, User

_sequence = itertools.count(1)
RESOLVED_STATUSES = frozenset({TicketStatus.RESOLVED, TicketStatus.CLOSED})


def create_user(
    session: Session,
    *,
    email: str | None = None,
    display_name: str = "Test User",
    status: UserStatus = UserStatus.ACTIVE,
    is_tech_lead: bool = False,
    has_signed_in: bool | None = None,
) -> User:
    number = next(_sequence)
    signed_in = status != UserStatus.INVITED if has_signed_in is None else has_signed_in
    user = User(
        email=email or f"user{number}@optiminastic.com",
        display_name=display_name,
        status=status,
        is_tech_lead=is_tech_lead,
        google_sub=f"google-sub-{number}" if signed_in else None,
    )
    session.add(user)
    session.commit()
    return user


def create_project(
    session: Session,
    *,
    lead: User,
    key: str | None = None,
    name: str | None = None,
    members: Iterable[User] = (),
    archived: bool = False,
) -> Project:
    """A project whose lead is always a member; `members` may repeat the lead or each other."""
    number = next(_sequence)
    project = Project(
        key=key or f"P{number}",
        name=name or f"Project {number}",
        lead=lead,
        archived_at=utc_now() if archived else None,
    )
    session.add(project)
    unique_members = {user.id: user for user in (lead, *members)}
    for user in unique_members.values():
        session.add(ProjectMember(project=project, user=user))
    session.commit()
    return project


def create_ticket(
    session: Session,
    *,
    project: Project | None = None,
    reporter: User | None = None,
    assignee: User | None = None,
    title: str = "Test ticket",
    description: str = "",
    type: TicketType = TicketType.BUG,
    priority: TicketPriority = TicketPriority.MEDIUM,
    status: TicketStatus = TicketStatus.OPEN,
    resolution: TicketResolution | None = None,
    watchers: Iterable[User] = (),
    deleted: bool = False,
) -> Ticket:
    """A ticket written directly, without history; the reporter and assignee default to the lead.

    A resolved or closed ticket gets resolution `fixed` unless one is given.
    """
    project = project or create_project(session, lead=create_user(session))
    number = project.next_ticket_number
    project.next_ticket_number = number + 1
    is_resolved = status in RESOLVED_STATUSES
    now = utc_now()
    ticket = Ticket(
        project=project,
        number=number,
        title=title,
        description=description,
        type=type,
        priority=priority,
        status=status,
        resolution=(resolution or TicketResolution.FIXED) if is_resolved else None,
        reporter=reporter or project.lead,
        assignee=assignee or project.lead,
        resolved_at=now if is_resolved else None,
        closed_at=now if status == TicketStatus.CLOSED else None,
        deleted_at=now if deleted else None,
    )
    session.add(ticket)
    session.flush()
    for user in {user.id: user for user in watchers}.values():
        session.add(TicketWatcher(ticket_id=ticket.id, user_id=user.id))
    session.commit()
    return ticket


def sign_in_as(client: TestClient, settings: Settings, user: User) -> None:
    token = create_session_token(user.id, settings.session_secret.get_secret_value(), utc_now())
    client.cookies.set(SESSION_COOKIE_NAME, token)
