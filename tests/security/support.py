"""Helpers for the security tests: the route inventory and hand-built session tokens.

The inventory is read from the app itself, so routes added later are covered automatically.
"""

import base64
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from typing import Any
from uuid import UUID

import jwt
from fastapi import FastAPI
from fastapi.routing import APIRoute, RouteContext, iter_route_contexts
from fastapi.testclient import TestClient
from starlette.routing import Route

from app.core.config import AppEnv, Settings
from app.core.constants import (
    CLIENT_HEADER_NAME,
    CLIENT_HEADER_VALUE,
    SESSION_COOKIE_NAME,
    SESSION_TOKEN_ALGORITHM,
)
from app.main import create_app
from tests.conftest import (
    COMPANY_DOMAIN,
    DEFAULT_TEST_DATABASE_URL,
    TEST_FRONTEND_ORIGIN,
    TEST_GOOGLE_CLIENT_ID,
    TEST_SESSION_SECRET,
    TEST_TECH_LEAD_EMAIL,
)

TEST_DATABASE_URL_VARIABLE = "TEST_DATABASE_URL"
WEB_CLIENT_HEADERS = {CLIENT_HEADER_NAME: CLIENT_HEADER_VALUE}
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

PATH_PARAMETER = re.compile(r"\{(?P<name>[^}:]+)(?::[^}]*)?\}")
ID_PARAMETER_SUFFIX = "id"
SAMPLE_ID = UUID("7d0b8a52-4f4e-4c2b-9f59-6b1e0f3c2a10")
SAMPLE_KEY = "AVR-1"
OAUTH2_REDIRECT_SUFFIX = "/oauth2-redirect"

TOKEN_SEGMENT_SEPARATOR = "."
UNSIGNED_ALGORITHM = "none"
BASE64_PADDING = "="
JSON_COMPACT_SEPARATORS = (",", ":")

AppFactory = Callable[[Settings], FastAPI]


@dataclass(frozen=True)
class Operation:
    """One method on one route template, for example POST /api/tickets/{key}/transitions."""

    method: str
    path: str

    @property
    def url(self) -> str:
        """The template with sample values: ids become a UUID, anything else a ticket key."""
        return PATH_PARAMETER.sub(_sample_value, self.path)

    @property
    def signature(self) -> tuple[str, str]:
        return self.method, self.path

    def __str__(self) -> str:
        return f"{self.method} {self.path}"


def _sample_value(match: re.Match[str]) -> str:
    return str(SAMPLE_ID) if match["name"].endswith(ID_PARAMETER_SUFFIX) else SAMPLE_KEY


def inventory_settings() -> Settings:
    """Test settings for building an app at collection time; nothing connects anywhere."""
    return Settings(
        _env_file=None,
        app_env=AppEnv.TEST,
        database_url=os.environ.get(TEST_DATABASE_URL_VARIABLE, DEFAULT_TEST_DATABASE_URL),
        session_secret=TEST_SESSION_SECRET,
        google_client_id=TEST_GOOGLE_CLIENT_ID,
        allowed_google_domain=COMPANY_DOMAIN,
        tech_lead_email=TEST_TECH_LEAD_EMAIL,
        frontend_origin=TEST_FRONTEND_ORIGIN,
    )


@cache
def inventory_app() -> FastAPI:
    """The real app, built once to read its routes. The database engine never connects."""
    return create_app(inventory_settings())


def documentation_paths(app: FastAPI) -> frozenset[str]:
    """FastAPI's generated API documentation, which describes routes but serves no Raise data."""
    paths = {app.openapi_url, app.docs_url, app.redoc_url}
    if app.docs_url:
        paths.add(f"{app.docs_url}{OAUTH2_REDIRECT_SUFFIX}")
    return frozenset(path for path in paths if path)


def route_contexts(app: FastAPI) -> list[RouteContext]:
    """Every route with its full path, including routes of included routers."""
    return list(iter_route_contexts(app.routes))


def unclassified_routes(app: FastAPI) -> list[str]:
    """Routes that are neither API operations nor the generated documentation."""
    docs = documentation_paths(app)
    return [
        f"{type(context.original_route).__name__} {context.path}"
        for context in route_contexts(app)
        if not isinstance(context.original_route, APIRoute)
        and not (isinstance(context.original_route, Route) and context.path in docs)
    ]


def api_operations(app: FastAPI) -> list[Operation]:
    operations = {
        Operation(method, context.path)
        for context in route_contexts(app)
        if isinstance(context.original_route, APIRoute) and context.path and context.methods
        for method in context.methods
    }
    return sorted(operations, key=lambda operation: (operation.path, operation.method))


def mint_token(
    claims: dict[str, Any],
    *,
    secret: str = TEST_SESSION_SECRET,
    algorithm: str = SESSION_TOKEN_ALGORITHM,
) -> str:
    return jwt.encode(claims, secret, algorithm=algorithm)


def unsigned_token(claims: dict[str, Any]) -> str:
    """A token that declares `alg: none` and carries an empty signature."""
    header = {"alg": UNSIGNED_ALGORITHM, "typ": "JWT"}
    segments = [_base64url_json(header), _base64url_json(claims), ""]
    return TOKEN_SEGMENT_SEPARATOR.join(segments)


def with_payload_of(token: str, donor: str) -> str:
    """`token` with its payload replaced by the payload of `donor`, keeping the signature."""
    header, _, signature = token.split(TOKEN_SEGMENT_SEPARATOR)
    _, donor_payload, _ = donor.split(TOKEN_SEGMENT_SEPARATOR)
    return TOKEN_SEGMENT_SEPARATOR.join([header, donor_payload, signature])


def _base64url_json(value: dict[str, Any]) -> str:
    raw = json.dumps(value, separators=JSON_COMPACT_SEPARATORS, default=str).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip(BASE64_PADDING)


def use_session_token(client: TestClient, token: str) -> None:
    client.cookies.set(SESSION_COOKIE_NAME, token)
