from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import (
    CannotDeactivateSelfError,
    FieldError,
    NotFoundError,
    UserAlreadyExistsError,
    ValidationError,
)
from app.domain.enums import UserStatus
from app.domain.projects import ensure_not_leading_projects
from app.domain.users import (
    default_display_name,
    ensure_active_tech_lead_remains,
    is_email_in_domain,
    normalize_email,
    removes_active_tech_lead,
    status_after_reactivation,
)
from app.models import User
from app.repositories.project_repository import ProjectRepository
from app.repositories.user_repository import UserRepository
from app.services.ticket_reassignment import TicketReassignments

USER_NOT_FOUND_DETAIL = "User not found."
EMAIL_FIELD = "email"


class UserService:
    def __init__(self, session: Session, settings: Settings) -> None:
        self._session = session
        self._users = UserRepository(session)
        self._projects = ProjectRepository(session)
        self._reassignments = TicketReassignments(session)
        self._settings = settings

    def list_users(
        self,
        *,
        query: str | None,
        statuses: Sequence[UserStatus] | None,
        page: int,
        page_size: int,
    ) -> tuple[list[User], int]:
        offset = (page - 1) * page_size
        return self._users.search(query=query, statuses=statuses, offset=offset, limit=page_size)

    def invite_user(self, *, email: str, display_name: str | None) -> User:
        normalized_email = normalize_email(email)
        domain = self._settings.allowed_google_domain
        if not is_email_in_domain(normalized_email, domain):
            raise ValidationError([FieldError(EMAIL_FIELD, f"Email must be an @{domain} address.")])
        if self._users.get_by_email(normalized_email) is not None:
            raise UserAlreadyExistsError()

        user = User(
            email=normalized_email,
            display_name=(display_name or "").strip() or default_display_name(normalized_email),
            status=UserStatus.INVITED,
        )
        self._users.add(user)
        try:
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise UserAlreadyExistsError() from exc
        return user

    def update_user(
        self,
        *,
        actor: User,
        user_id: UUID,
        status: UserStatus | None,
        is_tech_lead: bool | None,
    ) -> User:
        user = self._users.get_by_id(user_id)
        if user is None:
            raise NotFoundError(USER_NOT_FOUND_DETAIL)

        new_status = self._resolve_status(user, status)
        new_is_tech_lead = user.is_tech_lead if is_tech_lead is None else is_tech_lead
        deactivating = new_status == UserStatus.DEACTIVATED and user.status != new_status
        if new_status == UserStatus.DEACTIVATED and user.id == actor.id:
            raise CannotDeactivateSelfError()
        if deactivating:
            ensure_not_leading_projects(
                display_name=user.display_name,
                led_project_keys=self._projects.project_keys_led_by(user.id),
            )
        if removes_active_tech_lead(
            before_is_tech_lead=user.is_tech_lead,
            before_status=user.status,
            after_is_tech_lead=new_is_tech_lead,
            after_status=new_status,
        ):
            ensure_active_tech_lead_remains(
                active_tech_lead_count=self._users.count_active_tech_leads(for_update=True)
            )

        if deactivating:
            self._release_work(user, actor)
        user.status = new_status
        user.is_tech_lead = new_is_tech_lead
        self._session.commit()
        return user

    def deactivate_for_offboarding(self, *, identity_id: UUID | None, email: str) -> User:
        """Offboard a user on instruction from Optiminastic ID.

        Same invariants as the human path in `update_user`, minus the
        self-deactivation guard, which exists to stop an admin locking
        themselves out and has no meaning here.

        Deliberately loud rather than best-effort: if offboarding cannot complete
        (they lead a project, or they are the last tech lead) this raises, the
        identity service sees a 409, and a person resolves it. Silently skipping
        would leave someone with access while every dashboard says they are gone.
        """
        user = self._resolve_for_offboarding(identity_id, email)
        if user.status == UserStatus.DEACTIVATED:
            return user  # idempotent: replaying the fan-out must be harmless

        ensure_not_leading_projects(
            display_name=user.display_name,
            led_project_keys=self._projects.project_keys_led_by(user.id),
        )
        if removes_active_tech_lead(
            before_is_tech_lead=user.is_tech_lead,
            before_status=user.status,
            after_is_tech_lead=user.is_tech_lead,
            after_status=UserStatus.DEACTIVATED,
        ):
            ensure_active_tech_lead_remains(
                active_tech_lead_count=self._users.count_active_tech_leads(for_update=True)
            )

        # Attributed to the departing user: no human pressed a button in Raise,
        # and the history entry already carries USER_DEACTIVATED as the reason.
        self._release_work(user, user)
        user.status = UserStatus.DEACTIVATED
        self._session.commit()
        return user

    def reactivate_for_onboarding(self, *, identity_id: UUID | None, email: str) -> User:
        """Restore sign-in only.

        Project memberships and ticket assignments released at offboarding are
        NOT restored: they were given away deliberately, and silently taking them
        back would put someone on work that has since moved to another person.
        """
        user = self._resolve_for_offboarding(identity_id, email)
        if user.status != UserStatus.DEACTIVATED:
            return user
        user.status = status_after_reactivation(has_signed_in=user.last_login_at is not None)
        self._session.commit()
        return user

    def _resolve_for_offboarding(self, identity_id: UUID | None, email: str) -> User:
        user = self._users.get_by_identity_id(identity_id) if identity_id else None
        if user is None:
            user = self._users.get_by_email(normalize_email(email))
        if user is None:
            raise NotFoundError(USER_NOT_FOUND_DETAIL)
        return user

    def _release_work(self, user: User, actor: User) -> None:
        """Same as removal from every project: unresolved tickets go back to each lead."""
        self._reassignments.after_user_deactivated(user_id=user.id, actor_id=actor.id)
        self._projects.remove_memberships_of(user.id)

    @staticmethod
    def _resolve_status(user: User, requested: UserStatus | None) -> UserStatus:
        if requested is None:
            return user.status
        if requested == UserStatus.DEACTIVATED:
            return UserStatus.DEACTIVATED
        if user.status != UserStatus.DEACTIVATED:
            return user.status
        return status_after_reactivation(has_signed_in=user.google_sub is not None)
