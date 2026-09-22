"""Service-to-service endpoints, called by Optiminastic ID. Not for browsers.

Offboarding is a fan-out, not an expiry. Disabling somebody in the identity
provider stops them starting a NEW session; it does nothing to the session
cookie Raise already gave them, which lives 24 hours. This is the endpoint that
actually revokes access: it flips the local row, and `get_current_user` rejects
a non-ACTIVE user on the very next request.

Authenticated by a shared secret rather than a session, because the caller is a
service with no user. Constant-time comparison, and 503 rather than an open door
when the secret is not configured.
"""

from __future__ import annotations

import secrets
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, EmailStr, Field

from app.api.dependencies import AppSettings, DbSession
from app.core.errors import ForbiddenError
from app.schemas.user import UserOut
from app.services.user_service import UserService

router = APIRouter(prefix="/internal/identity", tags=["internal"])

INTERNAL_SECRET_HEADER = "X-Internal-Secret"
NOT_CONFIGURED_DETAIL = "Internal API is not configured."


class IdentityEventIn(BaseModel):
    """Both keys are sent: `identity_id` is authoritative, `email` is the fallback
    for users who have not yet signed in through Optiminastic ID and so are
    still unbound."""

    email: EmailStr
    identity_id: UUID | None = None
    reason: str = Field(default="", max_length=200)


def require_internal_secret(
    settings: AppSettings,
    x_internal_secret: Annotated[str | None, Header(alias=INTERNAL_SECRET_HEADER)] = None,
) -> None:
    if not settings.internal_api_secret:
        # Refuse rather than allow. An unconfigured secret must never mean
        # "no check needed".
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=NOT_CONFIGURED_DETAIL
        )
    expected = settings.internal_api_secret.get_secret_value()
    if not x_internal_secret or not secrets.compare_digest(x_internal_secret, expected):
        raise ForbiddenError("Invalid internal secret.")


Guarded = Depends(require_internal_secret)


@router.post("/deactivate", response_model=UserOut, dependencies=[Guarded])
def deactivate(payload: IdentityEventIn, session: DbSession, settings: AppSettings) -> object:
    """Revoke access. Raises 409 if Raise cannot let this person go yet - they
    lead a project, or they are the last active tech lead. A human resolves it;
    this must not silently half-succeed."""
    return UserService(session, settings).deactivate_for_offboarding(
        identity_id=payload.identity_id, email=str(payload.email)
    )


@router.post("/reactivate", response_model=UserOut, dependencies=[Guarded])
def reactivate(payload: IdentityEventIn, session: DbSession, settings: AppSettings) -> object:
    """Restore sign-in only. Project memberships and ticket assignments released
    at offboarding stay released."""
    return UserService(session, settings).reactivate_for_onboarding(
        identity_id=payload.identity_id, email=str(payload.email)
    )
