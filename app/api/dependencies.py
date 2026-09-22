from collections.abc import Iterator
from typing import Annotated

from fastapi import BackgroundTasks, Depends, Request
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import SESSION_COOKIE_NAME
from app.core.errors import ForbiddenError, NotAuthenticatedError
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.security import decode_session_token
from app.db.database import Database
from app.domain.enums import UserStatus
from app.integrations.email.base import EmailSender
from app.integrations.google_auth import GoogleTokenVerifier
from app.integrations.oidc import KeycloakOidcClient, OidcClient
from app.integrations.storage.base import FileStorage
from app.models import User
from app.repositories.user_repository import UserRepository
from app.services.attachment_service import AttachmentService
from app.services.auth_service import AuthService
from app.services.board_service import BoardService
from app.services.comment_service import CommentService
from app.services.notification_emails import NotificationEmails, deliver_committed_emails
from app.services.notification_service import NotificationService
from app.services.project_service import ProjectService
from app.services.ticket_service import TicketService
from app.services.user_service import UserService

TECH_LEAD_ONLY_DETAIL = "Only the tech lead can do this."


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_database(request: Request) -> Database:
    return request.app.state.database


def get_google_verifier(request: Request) -> GoogleTokenVerifier:
    return request.app.state.google_verifier


def get_auth_rate_limiter(request: Request) -> SlidingWindowRateLimiter:
    return request.app.state.auth_rate_limiter


def get_email_sender(request: Request) -> EmailSender | None:
    """None when SMTP is not configured."""
    return request.app.state.email_sender


def get_file_storage(request: Request) -> FileStorage | None:
    """None when file storage is not configured."""
    return request.app.state.file_storage


AppSettings = Annotated[Settings, Depends(get_app_settings)]


def get_oidc_client(request: Request) -> OidcClient:
    """One client per process: it caches discovery metadata and JWKS, which are
    configuration rather than per-request data."""
    client = getattr(request.app.state, "oidc_client", None)
    if client is None:
        settings: Settings = request.app.state.settings
        client = KeycloakOidcClient(
            issuer=str(settings.oidc_issuer),
            client_id=str(settings.oidc_client_id),
            client_secret=settings.oidc_client_secret.get_secret_value()
            if settings.oidc_client_secret
            else "",
        )
        request.app.state.oidc_client = client
    return client


Oidc = Annotated[OidcClient, Depends(get_oidc_client)]


def get_session(database: Annotated[Database, Depends(get_database)]) -> Iterator[Session]:
    session = database.session()
    try:
        yield session
    finally:
        session.close()


DbSession = Annotated[Session, Depends(get_session)]


def get_current_user(request: Request, session: DbSession, settings: AppSettings) -> User:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        raise NotAuthenticatedError()
    user_id = decode_session_token(token, settings.session_secret.get_secret_value())
    user = UserRepository(session).get_by_id(user_id)
    if user is None or user.status != UserStatus.ACTIVE:
        raise NotAuthenticatedError()
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_tech_lead(user: CurrentUser) -> User:
    if not user.is_tech_lead:
        raise ForbiddenError(TECH_LEAD_ONLY_DETAIL)
    return user


TechLead = Annotated[User, Depends(require_tech_lead)]


def get_notification_emails(
    session: DbSession,
    settings: AppSettings,
    background_tasks: BackgroundTasks,
    sender: Annotated[EmailSender | None, Depends(get_email_sender)],
) -> NotificationEmails | None:
    """Emails queued during this request, sent after the response once the work has committed.

    None when SMTP is not configured, so no email is prepared.
    """
    if sender is None:
        return None
    emails = NotificationEmails(session, frontend_origin=settings.frontend_origin)
    background_tasks.add_task(deliver_committed_emails, emails, sender)
    return emails


NotificationEmailsDep = Annotated[NotificationEmails | None, Depends(get_notification_emails)]


def get_notification_service(
    session: DbSession, emails: NotificationEmailsDep
) -> NotificationService:
    return NotificationService(session, emails=emails)


NotificationServiceDep = Annotated[NotificationService, Depends(get_notification_service)]


def get_auth_service(
    session: DbSession,
    settings: AppSettings,
    verifier: Annotated[GoogleTokenVerifier, Depends(get_google_verifier)],
) -> AuthService:
    return AuthService(session, verifier, settings)


def get_user_service(session: DbSession, settings: AppSettings) -> UserService:
    return UserService(session, settings)


def get_project_service(session: DbSession) -> ProjectService:
    return ProjectService(session)


def get_ticket_service(session: DbSession, notifications: NotificationServiceDep) -> TicketService:
    return TicketService(session, notifications=notifications)


def get_comment_service(
    session: DbSession, notifications: NotificationServiceDep
) -> CommentService:
    return CommentService(session, notifications=notifications)


def get_attachment_service(
    session: DbSession, storage: Annotated[FileStorage | None, Depends(get_file_storage)]
) -> AttachmentService:
    return AttachmentService(session, storage)


def get_board_service(session: DbSession) -> BoardService:
    return BoardService(session)
