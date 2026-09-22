"""Fixtures for integration tests, isolated from the developer's shell environment."""

import pytest

from app.core.config import Settings
from tests.unit.integrations.support import BASE_SETTINGS, INTEGRATION_ENV_VARS, SettingsFactory


@pytest.fixture
def make_settings(monkeypatch: pytest.MonkeyPatch) -> SettingsFactory:
    for name in INTEGRATION_ENV_VARS:
        monkeypatch.delenv(name, raising=False)

    def build(**overrides: object) -> Settings:
        return Settings(_env_file=None, **{**BASE_SETTINGS, **overrides})

    return build
