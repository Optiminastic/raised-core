"""Which files may be attached, how they are named, and where they are stored.

Pure functions with no I/O. The stored and served content type always comes from the
allowlist, never from what the browser claimed.
"""

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from uuid import UUID

from app.core.constants import MAX_ATTACHMENT_BYTES
from app.integrations.storage.constants import (
    ATTACHMENT_KEY_PREFIX,
    DEFAULT_CONTENT_TYPE,
    FALLBACK_FILE_NAME,
    FILE_EXTENSION_MAX_LENGTH,
    FILE_NAME_MAX_LENGTH,
    MIN_ATTACHMENT_BYTES,
)


class AttachmentRejection(StrEnum):
    TOO_LARGE = "attachment_too_large"
    TYPE_NOT_ALLOWED = "attachment_type_not_allowed"
    EMPTY = "attachment_empty"


@dataclass(frozen=True)
class AllowedFileType:
    content_type: str
    """Canonical type that is stored and served."""
    accepted_content_types: frozenset[str]
    """Types browsers are known to send for this extension."""
    inline: bool


@dataclass(frozen=True)
class AttachmentCheck:
    file_name: str
    content_type: str | None
    reason: AttachmentRejection | None

    @property
    def allowed(self) -> bool:
        return self.reason is None


def _allowed(content_type: str, *aliases: str, inline: bool) -> AllowedFileType:
    return AllowedFileType(content_type, frozenset({content_type, *aliases}), inline)


_JPEG = _allowed("image/jpeg", "image/pjpeg", inline=True)

ALLOWED_ATTACHMENT_TYPES = MappingProxyType(
    {
        "png": _allowed("image/png", inline=True),
        "jpg": _JPEG,
        "jpeg": _JPEG,
        "gif": _allowed("image/gif", inline=True),
        "webp": _allowed("image/webp", inline=True),
        "mp4": _allowed("video/mp4", inline=True),
        "webm": _allowed("video/webm", inline=True),
        "mov": _allowed("video/quicktime", inline=True),
        "pdf": _allowed("application/pdf", inline=True),
        "txt": _allowed("text/plain", inline=False),
        # Browsers often have no registered type for .log files.
        "log": _allowed("text/plain", "text/x-log", DEFAULT_CONTENT_TYPE, inline=False),
        # Windows reports CSV files as Excel documents.
        "csv": _allowed("text/csv", "application/vnd.ms-excel", "text/plain", inline=False),
        "json": _allowed("application/json", inline=False),
        "zip": _allowed(
            "application/zip", "application/x-zip-compressed", "application/x-zip", inline=False
        ),
    }
)

# Active content that can run script in the browser. Rejected even if added to the allowlist.
BLOCKED_EXTENSIONS = frozenset({"svg", "svgz", "htm", "html", "xhtml", "xht", "shtml"})
BLOCKED_CONTENT_TYPES = frozenset({"image/svg+xml", "text/html", "application/xhtml+xml"})

INLINE_CONTENT_TYPES = frozenset(
    allowed.content_type for allowed in ALLOWED_ATTACHMENT_TYPES.values() if allowed.inline
)

_PATH_SEPARATORS = re.compile(r"[\\/]")
_UNSAFE_CHARACTERS = re.compile(r"[^\w\-. ()]")
_REPEATED_SEPARATORS = re.compile(r"([ _.])\1+")
_EDGE_CHARACTERS = " ._"


def normalize_content_type(content_type: str | None) -> str:
    """Lowercase media type without parameters, for example 'text/plain'."""
    media_type = (content_type or "").split(";", 1)[0].strip().lower()
    return media_type or DEFAULT_CONTENT_TYPE


def is_inline_type(content_type: str) -> bool:
    """Images, videos, and PDFs open in the browser; everything else downloads."""
    return normalize_content_type(content_type) in INLINE_CONTENT_TYPES


def sanitize_file_name(name: str) -> str:
    """A display-safe base name: no paths or control characters, extension kept, bounded length."""
    base_name = _PATH_SEPARATORS.split(unicodedata.normalize("NFKC", name))[-1]
    visible = "".join(char for char in base_name if not unicodedata.category(char).startswith("C"))
    cleaned = _REPEATED_SEPARATORS.sub(r"\1", _UNSAFE_CHARACTERS.sub("_", visible))
    stem, extension = _split_extension(cleaned.rstrip(_EDGE_CHARACTERS))
    stem = stem.strip(_EDGE_CHARACTERS)
    suffix = f".{extension}" if extension else ""
    if len(stem) + len(suffix) > FILE_NAME_MAX_LENGTH:
        stem = stem[: FILE_NAME_MAX_LENGTH - len(suffix)].rstrip(_EDGE_CHARACTERS)
    return f"{stem or FALLBACK_FILE_NAME}{suffix}"


def file_extension(file_name: str) -> str:
    return _split_extension(file_name)[1].lower()


def attachment_storage_key(ticket_id: UUID, attachment_id: UUID, file_name: str) -> str:
    return f"{ATTACHMENT_KEY_PREFIX}/{ticket_id}/{attachment_id}/{sanitize_file_name(file_name)}"


def validate_attachment(
    file_name: str, content_type: str | None, size_bytes: int
) -> AttachmentCheck:
    """Check one upload. Returns a rejection reason instead of raising."""
    safe_name = sanitize_file_name(file_name)
    allowed_type = _allowed_type(safe_name, normalize_content_type(content_type))
    if allowed_type is None:
        return AttachmentCheck(safe_name, None, AttachmentRejection.TYPE_NOT_ALLOWED)
    if size_bytes < MIN_ATTACHMENT_BYTES:
        return AttachmentCheck(safe_name, None, AttachmentRejection.EMPTY)
    if size_bytes > MAX_ATTACHMENT_BYTES:
        return AttachmentCheck(safe_name, None, AttachmentRejection.TOO_LARGE)
    return AttachmentCheck(safe_name, allowed_type.content_type, None)


def _allowed_type(file_name: str, content_type: str) -> AllowedFileType | None:
    extension = file_extension(file_name)
    if extension in BLOCKED_EXTENSIONS or content_type in BLOCKED_CONTENT_TYPES:
        return None
    allowed_type = ALLOWED_ATTACHMENT_TYPES.get(extension)
    if allowed_type is None or content_type not in allowed_type.accepted_content_types:
        return None
    return allowed_type


def _split_extension(name: str) -> tuple[str, str]:
    stem, dot, extension = name.rpartition(".")
    if not dot or len(extension) > FILE_EXTENSION_MAX_LENGTH:
        return name, ""
    return stem, extension
