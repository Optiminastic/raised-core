from app.core.config import Settings
from app.integrations.storage.memory import InMemoryFileStorage
from app.integrations.storage.s3 import S3FileStorage
from app.main import create_app
from tests.support.fakes import FakeGoogleVerifier

S3_SETTINGS = {
    "s3_endpoint_url": "http://localhost:9000",
    "s3_bucket": "raise-attachments",
    "s3_region": "us-east-1",
    "s3_access_key_id": "test-access-key",
    "s3_secret_access_key": "test-secret-key",
}


def test_storage_is_absent_when_settings_do_not_configure_it(settings: Settings) -> None:
    app = create_app(settings, google_verifier=FakeGoogleVerifier())

    assert settings.storage_configured is False
    assert app.state.file_storage is None


def test_configured_settings_build_s3_storage(settings: Settings) -> None:
    configured = Settings(_env_file=None, **{**settings.model_dump(), **S3_SETTINGS})

    app = create_app(configured, google_verifier=FakeGoogleVerifier())

    assert isinstance(app.state.file_storage, S3FileStorage)
    assert app.state.file_storage.bucket == "raise-attachments"


def test_injected_storage_wins_over_settings(settings: Settings) -> None:
    storage = InMemoryFileStorage()

    app = create_app(settings, google_verifier=FakeGoogleVerifier(), file_storage=storage)

    assert app.state.file_storage is storage
