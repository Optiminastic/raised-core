import re
from enum import StrEnum
from functools import lru_cache
from typing import Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.constants import SESSION_SECRET_MIN_LENGTH

DATABASE_DRIVER_SCHEME = "postgresql+psycopg://"
# Hosts such as Render hand out plain PostgreSQL URLs, which SQLAlchemy would
# map to psycopg2; Raise installs psycopg 3, so those schemes are rewritten.
PLAIN_POSTGRES_SCHEMES = ("postgres://", "postgresql://")
DEFAULT_SMTP_PORT = 587
MIN_TCP_PORT = 1
MAX_TCP_PORT = 65535
# A browser Origin: http or https, a host name or bracketed IPv6 address, and an optional port.
WEB_ORIGIN_PATTERN = re.compile(
    r"https?://(?:[a-z0-9-]+(?:\.[a-z0-9-]+)*|\[[0-9a-f:.]+\])(?::[0-9]{1,5})?"
)
ORIGIN_TRAILING_SLASH = "/"
FRONTEND_ORIGIN_FORMAT_MESSAGE = (
    "must be one web origin such as https://raise.optiminastic.com, without a path or wildcard"
)
OPTIONAL_INTEGRATION_FIELDS = (
    "s3_endpoint_url",
    "s3_bucket",
    "s3_region",
    "s3_access_key_id",
    "s3_secret_access_key",
    "smtp_host",
    "smtp_username",
    "smtp_password",
    "email_from",
    # An unset variable in a deployment config usually arrives as an empty
    # string, not as absent. Without these here, OIDC_CLIENT_SECRET="" would be
    # SecretStr("") rather than None and slip past the completeness check.
    "google_client_id",
    "oidc_issuer",
    "oidc_client_id",
    "oidc_client_secret",
    "oidc_redirect_uri",
    "internal_api_secret",
    "directory_base_url",
    "directory_api_secret",
)


class AppEnv(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class AuthMode(StrEnum):
    """Which sign-in paths are accepted.

    LEGACY is the default so that existing deployments and tests are unaffected
    until someone opts in - a migration must not make new configuration
    mandatory. Set AUTH_MODE=both to turn Optiminastic ID on alongside Google,
    then AUTH_MODE=oidc once it has bedded in. Rollback is one variable.
    """

    LEGACY = "legacy"
    OIDC = "oidc"
    BOTH = "both"

    @property
    def allows_oidc(self) -> bool:
        return self in (AuthMode.OIDC, AuthMode.BOTH)

    @property
    def allows_legacy_google(self) -> bool:
        return self in (AuthMode.LEGACY, AuthMode.BOTH)


class SmtpSecurity(StrEnum):
    """How the SMTP connection is encrypted. NONE is only for a local capture server."""

    STARTTLS = "starttls"
    SSL = "ssl"
    NONE = "none"


def _has_valid_port(origin: str) -> bool:
    try:
        port = urlsplit(origin).port
    except ValueError:
        return False
    return port is None or MIN_TCP_PORT <= port <= MAX_TCP_PORT


def _missing_from_partial_group(group: dict[str, object | None]) -> list[str]:
    """Names left unset in a group that must be set together; empty when all or none are set."""
    missing = [name for name, value in group.items() if value is None]
    return [] if len(missing) == len(group) else missing


class Settings(BaseSettings):
    """Runtime configuration, read from environment variables or backend/.env."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: AppEnv = AppEnv.DEVELOPMENT
    database_url: str
    session_secret: SecretStr
    # Optional now: once AUTH_MODE is "oidc" this is unused, and requiring it
    # would stop the app booting the day it is removed from the environment.
    google_client_id: str | None = None
    allowed_google_domain: str = "optiminastic.com"

    # Optiminastic ID (Keycloak). Required when auth_mode allows OIDC.
    auth_mode: AuthMode = AuthMode.LEGACY
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: SecretStr | None = None
    oidc_redirect_uri: str | None = None
    # Shared secret for /api/internal/*, called by Optiminastic ID on offboarding.
    # Unset means those endpoints answer 503, never an open door.
    internal_api_secret: SecretStr | None = None

    # id-sync, the shared directory service. When unset, the Users page falls
    # back to showing only local (signed-in) users.
    directory_base_url: str | None = None
    directory_api_secret: SecretStr | None = None
    tech_lead_email: str = Field(min_length=3)
    frontend_origin: str = "http://localhost:3002"

    # File storage on an S3-compatible bucket. Unset means attachments are unavailable.
    s3_endpoint_url: str | None = None
    s3_bucket: str | None = None
    s3_region: str | None = None
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None

    # Outgoing email over SMTP. Unset means email notifications are not sent.
    smtp_host: str | None = None
    smtp_port: int = Field(default=DEFAULT_SMTP_PORT, ge=MIN_TCP_PORT, le=MAX_TCP_PORT)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_security: SmtpSecurity = SmtpSecurity.STARTTLS
    email_from: str | None = None

    @field_validator(*OPTIONAL_INTEGRATION_FIELDS, mode="before")
    @classmethod
    def _blank_means_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _integration_settings_are_complete(self) -> Self:
        groups = {
            "S3 storage": self._storage_settings(),
            "email": {"SMTP_HOST": self.smtp_host, "EMAIL_FROM": self.email_from},
            "SMTP credentials": {
                "SMTP_USERNAME": self.smtp_username,
                "SMTP_PASSWORD": self.smtp_password,
            },
        }
        for label, group in groups.items():
            missing = _missing_from_partial_group(group)
            if missing:
                raise ValueError(f"Incomplete {label} settings: also set {', '.join(missing)}")
        return self

    @model_validator(mode="after")
    def _auth_settings_are_usable(self) -> Self:
        if self.auth_mode.allows_oidc:
            missing = [
                name
                for name, value in {
                    "OIDC_ISSUER": self.oidc_issuer,
                    "OIDC_CLIENT_ID": self.oidc_client_id,
                    "OIDC_CLIENT_SECRET": self.oidc_client_secret,
                    "OIDC_REDIRECT_URI": self.oidc_redirect_uri,
                }.items()
                if value is None
            ]
            if missing:
                raise ValueError(
                    f"AUTH_MODE={self.auth_mode} needs Optiminastic ID settings: "
                    f"also set {', '.join(missing)}"
                )
            if self.app_env is AppEnv.PRODUCTION and not str(self.oidc_issuer).startswith(
                "https://"
            ):
                raise ValueError("OIDC_ISSUER must be https in production.")
        if self.auth_mode.allows_legacy_google and not self.google_client_id:
            raise ValueError(
                f"AUTH_MODE={self.auth_mode} still accepts Google sign-in: set GOOGLE_CLIENT_ID, "
                "or switch AUTH_MODE to 'oidc'."
            )
        return self

    @field_validator("database_url")
    @classmethod
    def _use_psycopg_driver(cls, value: str) -> str:
        url = value.strip()
        if url.startswith(DATABASE_DRIVER_SCHEME):
            return url
        for scheme in PLAIN_POSTGRES_SCHEMES:
            if url.startswith(scheme):
                return DATABASE_DRIVER_SCHEME + url.removeprefix(scheme)
        raise ValueError(f"must be a PostgreSQL URL starting with {DATABASE_DRIVER_SCHEME}")

    @field_validator("session_secret")
    @classmethod
    def _secret_is_long_enough(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < SESSION_SECRET_MIN_LENGTH:
            raise ValueError(f"must be at least {SESSION_SECRET_MIN_LENGTH} characters")
        return value

    @field_validator("allowed_google_domain", "tech_lead_email")
    @classmethod
    def _lowercase(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("frontend_origin")
    @classmethod
    def _single_web_origin(cls, value: str) -> str:
        """Exactly one origin, because CORS allows it with credentials.

        Starlette reads `*` as any origin and, with credentials, reflects every caller's Origin.
        """
        origin = value.strip().rstrip(ORIGIN_TRAILING_SLASH).lower()
        if WEB_ORIGIN_PATTERN.fullmatch(origin) is None or not _has_valid_port(origin):
            raise ValueError(FRONTEND_ORIGIN_FORMAT_MESSAGE)
        return origin

    @property
    def cookie_secure(self) -> bool:
        return self.app_env == AppEnv.PRODUCTION

    @property
    def storage_configured(self) -> bool:
        return all(value is not None for value in self._storage_settings().values())

    @property
    def email_configured(self) -> bool:
        return self.smtp_host is not None and self.email_from is not None

    def _storage_settings(self) -> dict[str, object | None]:
        """Storage values that must be set together, keyed by environment variable name."""
        return {
            "S3_BUCKET": self.s3_bucket,
            "S3_REGION": self.s3_region,
            "S3_ACCESS_KEY_ID": self.s3_access_key_id,
            "S3_SECRET_ACCESS_KEY": self.s3_secret_access_key,
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()
