import io
from collections.abc import Iterator
from urllib.parse import parse_qs, urlsplit

import pytest
from botocore.client import BaseClient
from botocore.exceptions import EndpointConnectionError, NoCredentialsError
from botocore.stub import Stubber

from app.core.errors import AppError
from app.integrations.storage.errors import StorageUnavailableError
from app.integrations.storage.s3 import S3FileStorage, create_s3_client
from tests.unit.integrations.support import LOCAL_STORAGE_SETTINGS, SettingsFactory

BUCKET = "raise-attachments"
KEY = "tickets/7b0a3f7e-1d53-4f8e-9a52-2d6d3c9b8a11/c4f1e2d3-5b6a-4c7d-8e9f-0a1b2c3d4e5f/shot.png"
PRESIGNED_TTL_SECONDS = 900


@pytest.fixture
def client(make_settings: SettingsFactory) -> BaseClient:
    return create_s3_client(make_settings(**LOCAL_STORAGE_SETTINGS))


@pytest.fixture
def stubber(client: BaseClient) -> Iterator[Stubber]:
    with Stubber(client) as active:
        yield active
        active.assert_no_pending_responses()


@pytest.fixture
def storage(client: BaseClient) -> S3FileStorage:
    return S3FileStorage(client, bucket=BUCKET)


def _query(url: str) -> dict[str, str]:
    return {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}


def test_client_uses_endpoint_region_and_path_style_addressing(client: BaseClient) -> None:
    assert client.meta.endpoint_url == "http://localhost:9000"
    assert client.meta.region_name == "us-east-1"
    assert client.meta.config.s3 == {"addressing_style": "path"}
    assert client.meta.config.signature_version == "s3v4"


def test_client_only_sends_checksums_when_required(client: BaseClient) -> None:
    # S3-compatible providers (MinIO versions, Backblaze B2) do not all accept the newer
    # default checksum trailers, so they are sent only when an operation requires them.
    assert client.meta.config.request_checksum_calculation == "when_required"
    assert client.meta.config.response_checksum_validation == "when_required"


def test_storage_error_is_a_502_app_error() -> None:
    error = StorageUnavailableError()

    assert isinstance(error, AppError)
    assert error.status_code == 502
    assert error.code == "storage_error"


def test_put_streams_the_file_with_content_type_and_length(
    storage: S3FileStorage, stubber: Stubber
) -> None:
    body = io.BytesIO(b"\x89PNG data")
    stubber.add_response(
        "put_object",
        {},
        {
            "Bucket": BUCKET,
            "Key": KEY,
            "Body": body,
            "ContentType": "image/png",
            "ContentLength": 9,
        },
    )

    storage.put(KEY, body, content_type="image/png", size_bytes=9)


def test_put_maps_client_errors(storage: S3FileStorage, stubber: Stubber) -> None:
    stubber.add_client_error("put_object", service_error_code="AccessDenied", http_status_code=403)

    with pytest.raises(StorageUnavailableError):
        storage.put(KEY, io.BytesIO(b"data"), content_type="image/png", size_bytes=4)


def test_delete_removes_the_object(storage: S3FileStorage, stubber: Stubber) -> None:
    stubber.add_response("delete_object", {}, {"Bucket": BUCKET, "Key": KEY})

    storage.delete(KEY)


def test_delete_maps_client_errors(storage: S3FileStorage, stubber: Stubber) -> None:
    stubber.add_client_error("delete_object", service_error_code="NoSuchBucket")

    with pytest.raises(StorageUnavailableError):
        storage.delete(KEY)


def test_connection_failures_are_mapped(
    storage: S3FileStorage, client: BaseClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreachable(**_kwargs: object) -> None:
        raise EndpointConnectionError(endpoint_url="http://localhost:9000")

    monkeypatch.setattr(client, "delete_object", unreachable)

    with pytest.raises(StorageUnavailableError):
        storage.delete(KEY)


def test_storage_errors_are_logged_without_the_file_name(
    storage: S3FileStorage, stubber: Stubber, caplog: pytest.LogCaptureFixture
) -> None:
    stubber.add_client_error("delete_object", service_error_code="AccessDenied")

    with pytest.raises(StorageUnavailableError):
        storage.delete(KEY)

    assert "AccessDenied" in caplog.text
    assert KEY.rsplit("/", 1)[0] in caplog.text
    assert "shot.png" not in caplog.text


def test_presigned_url_for_inline_types(storage: S3FileStorage) -> None:
    url = storage.presigned_download_url(
        KEY,
        file_name="shot.png",
        content_type="image/png",
        inline=True,
        expires_in_seconds=PRESIGNED_TTL_SECONDS,
    )

    parts = urlsplit(url)
    query = _query(url)
    assert parts.netloc == "localhost:9000"
    assert parts.path == f"/{BUCKET}/{KEY}"
    assert query["response-content-disposition"] == (
        "inline; filename=\"shot.png\"; filename*=UTF-8''shot.png"
    )
    assert query["response-content-type"] == "image/png"
    assert query["X-Amz-Expires"] == str(PRESIGNED_TTL_SECONDS)
    assert "X-Amz-Signature" in query


def test_presigned_url_for_downloads(storage: S3FileStorage) -> None:
    url = storage.presigned_download_url(
        "tickets/a/b/server log.txt",
        file_name="server log.txt",
        content_type="text/plain",
        inline=False,
        expires_in_seconds=PRESIGNED_TTL_SECONDS,
    )

    assert _query(url)["response-content-disposition"] == (
        "attachment; filename=\"server log.txt\"; filename*=UTF-8''server%20log.txt"
    )


@pytest.mark.parametrize("expires_in_seconds", [0, -1, 7 * 24 * 60 * 60 + 1])
def test_presigned_url_rejects_invalid_expiry(
    storage: S3FileStorage, expires_in_seconds: int
) -> None:
    with pytest.raises(ValueError, match="expires_in_seconds"):
        storage.presigned_download_url(
            KEY,
            file_name="shot.png",
            content_type="image/png",
            inline=True,
            expires_in_seconds=expires_in_seconds,
        )


def test_presign_failures_are_mapped(
    storage: S3FileStorage, client: BaseClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_credentials(*_args: object, **_kwargs: object) -> str:
        raise NoCredentialsError()

    monkeypatch.setattr(client, "generate_presigned_url", no_credentials)

    with pytest.raises(StorageUnavailableError):
        storage.presigned_download_url(
            KEY,
            file_name="shot.png",
            content_type="image/png",
            inline=True,
            expires_in_seconds=PRESIGNED_TTL_SECONDS,
        )
