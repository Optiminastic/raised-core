import io
from urllib.parse import parse_qs, urlsplit

import pytest

from app.integrations.storage.errors import StorageUnavailableError
from app.integrations.storage.memory import InMemoryFileStorage, StoredObject

KEY = "tickets/t-1/a-1/notes.txt"


def test_put_stores_bytes_and_metadata() -> None:
    storage = InMemoryFileStorage()

    storage.put(KEY, io.BytesIO(b"hello"), content_type="text/plain", size_bytes=5)

    assert storage.get(KEY) == StoredObject(data=b"hello", content_type="text/plain", size_bytes=5)
    assert KEY in storage.keys


def test_put_rejects_a_size_that_does_not_match_the_data() -> None:
    storage = InMemoryFileStorage()

    with pytest.raises(ValueError, match="size_bytes"):
        storage.put(KEY, io.BytesIO(b"hello"), content_type="text/plain", size_bytes=4)


def test_presigned_url_is_deterministic() -> None:
    storage = InMemoryFileStorage()
    arguments = {
        "file_name": "notes.txt",
        "content_type": "text/plain",
        "inline": False,
        "expires_in_seconds": 900,
    }

    first = storage.presigned_download_url(KEY, **arguments)
    second = storage.presigned_download_url(KEY, **arguments)

    assert first == second
    parts = urlsplit(first)
    query = {name: values[0] for name, values in parse_qs(parts.query).items()}
    assert f"{parts.scheme}://{parts.netloc}" == "https://storage.invalid"
    assert parts.path == f"/{KEY}"
    assert query == {
        "response-content-disposition": 'attachment; filename="notes.txt"; '
        "filename*=UTF-8''notes.txt",
        "response-content-type": "text/plain",
        "expires-in": "900",
    }


def test_presigned_url_rejects_invalid_expiry() -> None:
    with pytest.raises(ValueError, match="expires_in_seconds"):
        InMemoryFileStorage().presigned_download_url(
            KEY,
            file_name="notes.txt",
            content_type="text/plain",
            inline=False,
            expires_in_seconds=0,
        )


def test_delete_removes_and_records_the_key_even_when_missing() -> None:
    storage = InMemoryFileStorage()
    storage.put(KEY, io.BytesIO(b"hello"), content_type="text/plain", size_bytes=5)

    storage.delete(KEY)
    storage.delete("tickets/t-1/a-2/missing.txt")

    assert storage.get(KEY) is None
    assert storage.deleted_keys == [KEY, "tickets/t-1/a-2/missing.txt"]


def test_unavailable_storage_fails_every_operation() -> None:
    storage = InMemoryFileStorage(unavailable=True)

    with pytest.raises(StorageUnavailableError):
        storage.put(KEY, io.BytesIO(b"hello"), content_type="text/plain", size_bytes=5)
    with pytest.raises(StorageUnavailableError):
        storage.presigned_download_url(
            KEY,
            file_name="notes.txt",
            content_type="text/plain",
            inline=False,
            expires_in_seconds=900,
        )
    with pytest.raises(StorageUnavailableError):
        storage.delete(KEY)
    assert storage.keys == frozenset()
