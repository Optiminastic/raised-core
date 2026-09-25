"""The company directory, as shown on the Users page.

Every employee from the shared identity service (id-sync, sourced from Circle),
with Raise's own data overlaid for the people who have actually signed into
Raise: their app role and last sign-in. This is what turns the Users page from
"the handful who logged in" into "everyone, with status".

Read-only and available to any signed-in user. Inviting, promoting and
deactivating still go through the existing /users endpoints and only apply to
people who have a Raise account.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.dependencies import AppSettings, CurrentUser, DbSession
from app.schemas.common import UtcDateTime
from app.integrations.directory import DirectoryClient
from app.repositories.user_repository import UserRepository

router = APIRouter(prefix="/directory", tags=["directory"])
log = logging.getLogger(__name__)


class DirectoryPersonOut(BaseModel):
    employee_id: str
    employee_code: str | None
    email: str
    name: str | None
    designation: str | None
    department: str | None
    # Directory status: whether they are a current, active employee.
    is_active: bool
    # Raise-specific overlay, present only for people who have used Raise.
    has_raise_account: bool
    is_tech_lead: bool
    last_login_at: UtcDateTime | None
    # The Raise user id and raw account status, present only for people with a
    # Raise account. They let the Users page act on a person (make tech lead /
    # deactivate) via PATCH /users/{raise_user_id}; null for everyone else.
    raise_user_id: str | None = None
    raise_status: str | None = None



class DirectoryResponse(BaseModel):
    people: list[DirectoryPersonOut]
    total: int
    # False when id-sync is not configured and this is just local users.
    from_directory: bool


@router.get("", response_model=DirectoryResponse)
def list_directory(
    _: CurrentUser, session: DbSession, settings: AppSettings
) -> DirectoryResponse:
    users = UserRepository(session)

    base = settings.directory_base_url
    secret = settings.directory_api_secret
    if not base or not secret:
        # No id-sync: show local users only.
        local = users.search(query=None, statuses=None, offset=0, limit=1000)[0]
        people = [
            DirectoryPersonOut(
                employee_id=str(u.id),
                employee_code=None,
                email=u.email,
                name=u.display_name,
                designation=None,
                department=None,
                is_active=u.status.value == "active",
                has_raise_account=True,
                is_tech_lead=u.is_tech_lead,
                last_login_at=u.last_login_at,
                raise_user_id=str(u.id),
                raise_status=u.status.value,
            )
            for u in local
        ]
        return DirectoryResponse(people=people, total=len(people), from_directory=False)

    client = DirectoryClient(base, secret.get_secret_value())
    try:
        roster = client.list_employees()
    except Exception:  # noqa: BLE001 - never break the page if id-sync is down
        log.exception("Directory fetch failed; falling back to local users")
        local = users.search(query=None, statuses=None, offset=0, limit=1000)[0]
        people = [
            DirectoryPersonOut(
                employee_id=str(u.id), employee_code=None, email=u.email,
                name=u.display_name, designation=None, department=None,
                is_active=u.status.value == "active", has_raise_account=True,
                is_tech_lead=u.is_tech_lead, last_login_at=u.last_login_at,
                raise_user_id=str(u.id), raise_status=u.status.value,
            )
            for u in local
        ]
        return DirectoryResponse(people=people, total=len(people), from_directory=False)

    # Overlay Raise's local rows by email.
    local = users.search(query=None, statuses=None, offset=0, limit=2000)[0]
    by_email = {u.email.lower(): u for u in local}

    people: list[DirectoryPersonOut] = []
    for e in roster:
        u = by_email.get(e.email)
        people.append(
            DirectoryPersonOut(
                employee_id=e.employee_id,
                employee_code=e.employee_code,
                email=e.email,
                name=e.name,
                designation=e.designation,
                department=e.department,
                # In Raise, "active" means active IN RAISE, not employed at the
                # company: someone who has never signed in to Raise (no local user
                # row) is Inactive here, regardless of their Circle status. Circle's
                # employment status (e.is_active) is intentionally not used.
                is_active=bool(u and u.status.value == "active"),
                has_raise_account=u is not None,
                is_tech_lead=bool(u and u.is_tech_lead),
                last_login_at=u.last_login_at if u else None,
                raise_user_id=str(u.id) if u else None,
                raise_status=u.status.value if u else None,
            )
        )
    people.sort(key=lambda p: (p.name or p.email).lower())
    return DirectoryResponse(people=people, total=len(people), from_directory=True)
