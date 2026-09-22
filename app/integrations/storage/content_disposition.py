"""Content-Disposition values (RFC 6266) with an RFC 8187 UTF-8 file name."""

import unicodedata
from urllib.parse import quote

from app.integrations.storage.attachment_policy import sanitize_file_name

INLINE = "inline"
ATTACHMENT = "attachment"


def content_disposition(file_name: str, *, inline: bool) -> str:
    """For example: attachment; filename="resume.pdf"; filename*=UTF-8''r%C3%A9sum%C3%A9.pdf"""
    safe_name = sanitize_file_name(file_name)
    disposition = INLINE if inline else ATTACHMENT
    encoded_name = quote(safe_name, safe="")
    return (
        f"{disposition}; filename=\"{_ascii_fallback(safe_name)}\"; filename*=UTF-8''{encoded_name}"
    )


def _ascii_fallback(safe_name: str) -> str:
    """Plain ASCII name for clients that ignore filename*; accents are dropped, not escaped."""
    decomposed = unicodedata.normalize("NFKD", safe_name)
    return sanitize_file_name(decomposed.encode("ascii", "ignore").decode("ascii"))
