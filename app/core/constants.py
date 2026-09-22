"""Tunable values shared across the backend. Change them here, never inline."""

from datetime import timedelta
from typing import Literal

SESSION_COOKIE_NAME = "raise_session"
SESSION_COOKIE_PATH = "/"
SESSION_COOKIE_SAMESITE: Literal["lax"] = "lax"
# Cut from 7 days when sign-in moved to Optiminastic ID. Re-authenticating is
# now a silent redirect through a live SSO session rather than a Google popup,
# so a long TTL buys nothing - and it halves the window in which an offboarded
# person still holds a valid cookie.
SESSION_TTL = timedelta(hours=24)

# The short-lived cookie holding state, nonce and the PKCE verifier between
# /auth/login and /auth/callback.
OIDC_TX_COOKIE_NAME = "raise_oidc_tx"
OIDC_TX_TTL = timedelta(minutes=10)
SESSION_TOKEN_ALGORITHM = "HS256"
SESSION_SECRET_MIN_LENGTH = 32

CLIENT_HEADER_NAME = "X-Raise-Client"
CLIENT_HEADER_VALUE = "web"
CORS_PREFLIGHT_MAX_AGE_SECONDS = 600

AUTH_RATE_LIMIT_PER_MINUTE = 30
RATE_LIMIT_WINDOW = timedelta(minutes=1)

DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100

DISPLAY_NAME_MAX_LENGTH = 100
GOOGLE_CREDENTIAL_MAX_LENGTH = 4096
SEARCH_QUERY_MAX_LENGTH = 100

PROJECT_KEY_MAX_LENGTH = 10
PROJECT_NAME_MAX_LENGTH = 100
PROJECT_DESCRIPTION_MAX_LENGTH = 2000

TICKET_TITLE_MAX_LENGTH = 255
TICKET_DESCRIPTION_MAX_LENGTH = 32_000
COMMENT_BODY_MAX_LENGTH = 16_000

# Board (M6)
BOARD_COLUMN_LIMIT = 100
BOARD_CLOSED_VISIBLE_DAYS = 14

# Attachments (M4)
BYTES_PER_MEBIBYTE = 1024 * 1024
MAX_ATTACHMENT_BYTES = 25 * BYTES_PER_MEBIBYTE
MAX_FILES_PER_UPLOAD = 10
PRESIGNED_URL_TTL_SECONDS = 300

# Notifications and auto-close (M5)
AUTO_CLOSE_AFTER_DAYS = 7
AUTO_CLOSE_AFTER = timedelta(days=AUTO_CLOSE_AFTER_DAYS)
AUTO_CLOSE_BATCH_SIZE = 100
