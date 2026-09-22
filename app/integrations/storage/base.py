from typing import BinaryIO, Protocol

from app.integrations.storage.constants import PRESIGNED_URL_MAX_TTL_SECONDS


class FileStorage(Protocol):
    """A private object store. Implementations raise `StorageUnavailableError` on failure."""

    def put(self, key: str, data: BinaryIO, *, content_type: str, size_bytes: int) -> None:
        """Stream `size_bytes` bytes from `data` to `key`, replacing any existing object."""
        ...

    def presigned_download_url(
        self,
        key: str,
        *,
        file_name: str,
        content_type: str,
        inline: bool,
        expires_in_seconds: int,
    ) -> str:
        """A short-lived URL that serves the object with the given name, type, and disposition."""
        ...

    def delete(self, key: str) -> None:
        """Remove the object. Deleting a missing key is not an error."""
        ...


def ensure_valid_expiry(expires_in_seconds: int) -> None:
    if not 0 < expires_in_seconds <= PRESIGNED_URL_MAX_TTL_SECONDS:
        raise ValueError(
            f"expires_in_seconds must be between 1 and {PRESIGNED_URL_MAX_TTL_SECONDS}"
        )
