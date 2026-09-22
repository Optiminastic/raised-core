"""Settings values shared by integration tests."""

from collections.abc import Callable

from app.core.config import Settings

INTEGRATION_ENV_VARS = (
    "S3_ENDPOINT_URL",
    "S3_BUCKET",
    "S3_REGION",
    "S3_ACCESS_KEY_ID",
    "S3_SECRET_ACCESS_KEY",
    "SMTP_HOST",
    "SMTP_PORT",
    "SMTP_USERNAME",
    "SMTP_PASSWORD",
    "SMTP_SECURITY",
    "EMAIL_FROM",
)

BASE_SETTINGS: dict[str, object] = {
    "database_url": "postgresql+psycopg://raise:secret@localhost:5545/raise",
    "session_secret": "s" * 32,
    "google_client_id": "client-id",
    "tech_lead_email": "lead@optiminastic.com",
}

LOCAL_STORAGE_SETTINGS: dict[str, object] = {
    "s3_endpoint_url": "http://localhost:9000",
    "s3_bucket": "raise-attachments",
    "s3_region": "us-east-1",
    "s3_access_key_id": "test-access-key",
    "s3_secret_access_key": "test-secret-key",
}

LOCAL_EMAIL_SETTINGS: dict[str, object] = {
    "smtp_host": "localhost",
    "smtp_port": 1025,
    "smtp_security": "none",
    "email_from": "Raise <raise@localhost>",
}

SettingsFactory = Callable[..., Settings]
