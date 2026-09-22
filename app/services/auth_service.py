from uuid import UUID

from sqlalchemy.orm import Session

from app.core.clock import Clock, utc_now
from app.core.config import Settings
from app.core.errors import UserDeactivatedError
from app.domain.enums import UserStatus
from app.domain.users import (
    GoogleIdentity,
    IdentityClaims,
    default_display_name,
    ensure_claims_allowed,
    ensure_identity_allowed,
    should_bootstrap_tech_lead,
)
from app.integrations.google_auth import GoogleTokenVerifier
from app.models import User
from app.repositories.user_repository import UserRepository


class AuthService:
    def __init__(
        self,
        session: Session,
        verifier: GoogleTokenVerifier,
        settings: Settings,
        clock: Clock = utc_now,
    ) -> None:
        self._session = session
        self._users = UserRepository(session)
        self._verifier = verifier
        self._settings = settings
        self._clock = clock

    def sign_in_with_google(self, credential: str) -> User:
        identity = self._verifier.verify(credential)
        ensure_identity_allowed(identity, self._settings.allowed_google_domain)

        user = self._find_or_create(identity)
        if user.status == UserStatus.DEACTIVATED:
            raise UserDeactivatedError()

        user.google_sub = identity.subject
        user.display_name = identity.name or user.display_name
        user.avatar_url = identity.picture
        user.status = UserStatus.ACTIVE
        user.last_login_at = self._clock()
        if should_bootstrap_tech_lead(
            email=user.email,
            tech_lead_email=self._settings.tech_lead_email,
            active_tech_lead_count=self._users.count_active_tech_leads(for_update=True),
        ):
            user.is_tech_lead = True

        self._session.commit()
        return user

    def _find_or_create(self, identity: GoogleIdentity) -> User:
        existing = self._users.get_by_google_sub(identity.subject) or self._users.get_by_email(
            identity.email
        )
        if existing is not None:
            return existing

        user = User(
            email=identity.email,
            display_name=identity.name or default_display_name(identity.email),
            status=UserStatus.ACTIVE,
        )
        self._users.add(user)
        return user

    def sign_in_with_identity(self, claims: IdentityClaims) -> User:
        """Sign in a user asserted by Optiminastic ID.

        `employee_id` is read from its own claim, never from `sub`: `sub` is a
        Keycloak-local id, whereas employee_id is owned by the registry and is
        what survives replacing the identity provider.
        """
        ensure_claims_allowed(claims, self._settings.allowed_google_domain)

        identity_id = _parse_identity_id(claims.employee_id)
        user = self._find_or_create_for_identity(claims, identity_id)
        if user.status == UserStatus.DEACTIVATED:
            raise UserDeactivatedError()

        # Bind on first sight so later sign-ins take the fast path. Stays NULL
        # while id-sync has not stamped anyone yet - that is expected, not an
        # error, and matching falls back to email until then.
        if identity_id is not None:
            user.identity_id = identity_id
        user.display_name = claims.name or user.display_name
        user.avatar_url = claims.picture
        user.status = UserStatus.ACTIVE
        user.last_login_at = self._clock()
        if should_bootstrap_tech_lead(
            email=user.email,
            tech_lead_email=self._settings.tech_lead_email,
            active_tech_lead_count=self._users.count_active_tech_leads(for_update=True),
        ):
            user.is_tech_lead = True

        self._session.commit()
        return user

    def _find_or_create_for_identity(
        self, claims: IdentityClaims, identity_id: UUID | None
    ) -> User:
        """Immutable key first, then the legacy Google key, then email."""
        existing = None
        if identity_id is not None:
            existing = self._users.get_by_identity_id(identity_id)
        if existing is None:
            existing = self._users.get_by_email(claims.email)
        if existing is not None:
            return existing

        user = User(
            email=claims.email,
            display_name=claims.name or default_display_name(claims.email),
            status=UserStatus.ACTIVE,
        )
        self._users.add(user)
        return user


def _parse_identity_id(raw: str | None) -> UUID | None:
    """None when absent or unparseable.

    An unparseable value means the realm's employee_profile scope is
    misconfigured. Treating it as absent keeps people signed in - matching falls
    back to email - rather than locking everyone out over a claim format.
    """
    if not raw:
        return None
    try:
        return UUID(raw)
    except ValueError:
        return None
