"""FRONTEND_ORIGIN must be one exact web origin.

It becomes the only CORS origin allowed with credentials. Starlette treats `*` as "any origin"
and, because credentials are allowed, reflects whatever Origin a request sends, which would let
every site make signed-in requests with the Raise client header. Values that are not a bare
origin would never match a browser's Origin header and break sign-in instead.
"""

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from tests.security.support import inventory_settings


def settings_with_origin(origin: str) -> Settings:
    values = {**inventory_settings().model_dump(), "frontend_origin": origin}
    return Settings(_env_file=None, **values)


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("http://localhost:3002", "http://localhost:3002"),
        ("https://raise.optiminastic.com", "https://raise.optiminastic.com"),
        ("https://raise.optiminastic.com/", "https://raise.optiminastic.com"),
        ("  https://Raise.Optiminastic.com  ", "https://raise.optiminastic.com"),
    ],
)
def test_accepts_one_web_origin(given: str, expected: str) -> None:
    assert settings_with_origin(given).frontend_origin == expected


@pytest.mark.parametrize(
    "origin",
    [
        "*",
        "null",
        "",
        "raise.optiminastic.com",
        "ftp://raise.optiminastic.com",
        "https://raise.optiminastic.com/app",
        "https://raise.optiminastic.com?next=/",
        "https://raise.optiminastic.com#top",
        "https://user:password@raise.optiminastic.com",
        "https://raise.optiminastic.com,https://evil.example",
        "https://*.optiminastic.com",
        "http://localhost:0",
        "http://localhost:65536",
    ],
)
def test_rejects_anything_but_one_web_origin(origin: str) -> None:
    with pytest.raises(ValidationError):
        settings_with_origin(origin)
