"""Raise API entry point. Run with: uvicorn app.main:create_app --factory --port 8010"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.error_handlers import register_exception_handlers
from app.api.routes import (
    attachments,
    auth,
    board,
    comments,
    directory,
    health,
    internal,
    notifications,
    projects,
    tickets,
    users,
)
from app.core.client_header import RequireClientHeaderMiddleware
from app.core.config import Settings, get_settings
from app.core.constants import (
    AUTH_RATE_LIMIT_PER_MINUTE,
    CLIENT_HEADER_NAME,
    CORS_PREFLIGHT_MAX_AGE_SECONDS,
    RATE_LIMIT_WINDOW,
)
from app.core.logging import configure_logging
from app.core.rate_limit import SlidingWindowRateLimiter
from app.db.database import Database
from app.integrations.email.base import EmailSender
from app.integrations.email.factory import build_email_sender
from app.integrations.google_auth import GoogleIdTokenVerifier, GoogleTokenVerifier
from app.integrations.storage.base import FileStorage
from app.integrations.storage.factory import build_file_storage

API_TITLE = "Raise API"
API_VERSION = "0.1.0"
API_PREFIX = "/api"
ALLOWED_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]
ALLOWED_HEADERS = ["Content-Type", CLIENT_HEADER_NAME]


def create_app(
    settings: Settings | None = None,
    *,
    database: Database | None = None,
    google_verifier: GoogleTokenVerifier | None = None,
    oidc_client: object | None = None,
    file_storage: FileStorage | None = None,
    email_sender: EmailSender | None = None,
) -> FastAPI:
    """`file_storage` None means the storage configured in settings, which may be none.

    `email_sender` None likewise means the SMTP sender configured in settings, which may be none.
    """
    app_settings = settings or get_settings()
    configure_logging()
    owns_database = database is None
    app_database = database or Database(app_settings.database_url)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        if owns_database:
            app_database.dispose()

    app = FastAPI(title=API_TITLE, version=API_VERSION, lifespan=lifespan)
    app.state.settings = app_settings
    # Set eagerly only in tests; in production it is built lazily on first use
    # so the app boots without reaching the identity provider.
    if oidc_client is not None:
        app.state.oidc_client = oidc_client
    app.state.database = app_database
    app.state.google_verifier = google_verifier or GoogleIdTokenVerifier(
        app_settings.google_client_id
    )
    app.state.auth_rate_limiter = SlidingWindowRateLimiter(
        AUTH_RATE_LIMIT_PER_MINUTE, RATE_LIMIT_WINDOW
    )
    app.state.file_storage = (
        file_storage if file_storage is not None else build_file_storage(app_settings)
    )
    app.state.email_sender = (
        email_sender if email_sender is not None else build_email_sender(app_settings)
    )

    register_exception_handlers(app)
    app.add_middleware(RequireClientHeaderMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[app_settings.frontend_origin],
        allow_credentials=True,
        allow_methods=ALLOWED_METHODS,
        allow_headers=ALLOWED_HEADERS,
        max_age=CORS_PREFLIGHT_MAX_AGE_SECONDS,
    )
    app.include_router(build_api_router(), prefix=API_PREFIX)
    return app


def build_api_router() -> APIRouter:
    router = APIRouter()
    router.include_router(health.router)
    router.include_router(auth.router)
    router.include_router(internal.router)
    router.include_router(users.router)
    router.include_router(directory.router)
    router.include_router(projects.router)
    router.include_router(tickets.router)
    router.include_router(comments.router)
    router.include_router(attachments.router)
    router.include_router(board.router)
    router.include_router(notifications.router)
    return router
