"""Tunable values for file storage and attachments.

Limits shared with the rest of the app (`MAX_ATTACHMENT_BYTES`, `MAX_FILES_PER_UPLOAD`,
`PRESIGNED_URL_TTL_SECONDS`) live in `app.core.constants`.
"""

MIN_ATTACHMENT_BYTES = 1

ATTACHMENT_KEY_PREFIX = "tickets"
FILE_NAME_MAX_LENGTH = 150
# A suffix longer than this is part of the name, not a file extension.
FILE_EXTENSION_MAX_LENGTH = 16
FALLBACK_FILE_NAME = "attachment"
DEFAULT_CONTENT_TYPE = "application/octet-stream"

# SigV4 presigned URLs are valid for at most seven days.
PRESIGNED_URL_MAX_TTL_SECONDS = 7 * 24 * 60 * 60

S3_SIGNATURE_VERSION = "s3v4"
S3_ADDRESSING_STYLE = "path"
S3_MAX_ATTEMPTS = 3
S3_RETRY_MODE = "standard"
S3_CONNECT_TIMEOUT_SECONDS = 5
S3_READ_TIMEOUT_SECONDS = 60
# Newer boto3 adds CRC checksum trailers by default, which some S3-compatible providers reject.
S3_CHECKSUM_MODE = "when_required"

IN_MEMORY_STORAGE_BASE_URL = "https://storage.invalid"
