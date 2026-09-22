"""In-memory `FileStorage` for tests. Mirrors S3 behavior that callers rely on."""

from dataclasses import dataclass
from typing import BinaryIO
from urllib.parse import quote, urlencode

from app.integrations.storage.base import ensure_valid_expiry
from app.integrations.storage.constants import IN_MEMORY_STORAGE_BASE_URL
from app.integrations.storage.content_disposition import content_disposition
from app.integrations.storage.errors import StorageUnavailableError


@dataclass(frozen=True)
class StoredObject:
    data: bytes
    content_type: str
    size_bytes: int


class InMemoryFileStorage:
    """Set `unavailable` to simulate an outage: every operation raises StorageUnavailableError."""

    def __init__(self, *, unavailable: bool = False) -> None:
        self.unavailable = unavailable
        self.deleted_keys: list[str] = []
        self._objects: dict[str, StoredObject] = {}

    @property
    def keys(self) -> frozenset[str]:
        return frozenset(self._objects)

    def get(self, key: str) -> StoredObject | None:
        return self._objects.get(key)

    def put(self, key: str, data: BinaryIO, *, content_type: str, size_bytes: int) -> None:
        self._raise_if_unavailable()
        content = data.read()
        if len(content) != size_bytes:
            raise ValueError(f"size_bytes is {size_bytes} but the data has {len(content)} bytes")
        self._objects[key] = StoredObject(content, content_type, size_bytes)

    def presigned_download_url(
        self,
        key: str,
        *,
        file_name: str,
        content_type: str,
        inline: bool,
        expires_in_seconds: int,
    ) -> str:
        ensure_valid_expiry(expires_in_seconds)
        self._raise_if_unavailable()
        query = urlencode(
            {
                "response-content-disposition": content_disposition(file_name, inline=inline),
                "response-content-type": content_type,
                "expires-in": expires_in_seconds,
            }
        )
        return f"{IN_MEMORY_STORAGE_BASE_URL}/{quote(key)}?{query}"

    def delete(self, key: str) -> None:
        self._raise_if_unavailable()
        self._objects.pop(key, None)
        self.deleted_keys.append(key)

    def _raise_if_unavailable(self) -> None:
        if self.unavailable:
            raise StorageUnavailableError()
