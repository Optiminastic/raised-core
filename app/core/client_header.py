"""Reject state-changing requests that do not carry the Raise client header.

Browsers cannot add a custom header to a cross-site request without a CORS
preflight, and preflights from origins other than FRONTEND_ORIGIN fail.
Together with SameSite=Lax cookies this blocks cross-site request forgery.
"""

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.constants import CLIENT_HEADER_NAME, CLIENT_HEADER_VALUE
from app.core.errors import ForbiddenError, error_body

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
MISSING_CLIENT_HEADER_DETAIL = "Requests must come from the Raise web app."


class RequireClientHeaderMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in SAFE_METHODS:
            await self.app(scope, receive, send)
            return

        if Headers(scope=scope).get(CLIENT_HEADER_NAME) != CLIENT_HEADER_VALUE:
            response = JSONResponse(
                status_code=ForbiddenError.status_code,
                content=error_body(ForbiddenError.code, MISSING_CLIENT_HEADER_DETAIL),
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)
