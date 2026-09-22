"""S3-compatible `FileStorage` (AWS S3, Backblaze B2, MinIO) on boto3.

The bucket stays private: uploads go through the backend and downloads use short-lived
presigned URLs. Every boto error becomes `StorageUnavailableError`.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import BinaryIO

import boto3
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import SecretStr

from app.core.config import Settings
from app.core.logging import get_logger
from app.integrations.storage.base import ensure_valid_expiry
from app.integrations.storage.constants import (
    S3_ADDRESSING_STYLE,
    S3_CHECKSUM_MODE,
    S3_CONNECT_TIMEOUT_SECONDS,
    S3_MAX_ATTEMPTS,
    S3_READ_TIMEOUT_SECONDS,
    S3_RETRY_MODE,
    S3_SIGNATURE_VERSION,
)
from app.integrations.storage.content_disposition import content_disposition
from app.integrations.storage.errors import StorageUnavailableError

logger = get_logger("storage")

UNKNOWN_ERROR_CODE = "unknown"
UNSCOPED_KEY_REFERENCE = "(unscoped key)"


def create_s3_client(settings: Settings) -> BaseClient:
    config = Config(
        signature_version=S3_SIGNATURE_VERSION,
        s3={"addressing_style": S3_ADDRESSING_STYLE},
        retries={"max_attempts": S3_MAX_ATTEMPTS, "mode": S3_RETRY_MODE},
        connect_timeout=S3_CONNECT_TIMEOUT_SECONDS,
        read_timeout=S3_READ_TIMEOUT_SECONDS,
        request_checksum_calculation=S3_CHECKSUM_MODE,
        response_checksum_validation=S3_CHECKSUM_MODE,
    )
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        region_name=settings.s3_region,
        aws_access_key_id=_reveal(settings.s3_access_key_id),
        aws_secret_access_key=_reveal(settings.s3_secret_access_key),
        config=config,
    )


class S3FileStorage:
    def __init__(self, client: BaseClient, *, bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    @property
    def bucket(self) -> str:
        return self._bucket

    def put(self, key: str, data: BinaryIO, *, content_type: str, size_bytes: int) -> None:
        with _storage_errors("put", key):
            self._client.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=data,
                ContentType=content_type,
                ContentLength=size_bytes,
            )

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
        params = {
            "Bucket": self._bucket,
            "Key": key,
            "ResponseContentDisposition": content_disposition(file_name, inline=inline),
            "ResponseContentType": content_type,
        }
        with _storage_errors("presign", key):
            return self._client.generate_presigned_url(
                "get_object", Params=params, ExpiresIn=expires_in_seconds
            )

    def delete(self, key: str) -> None:
        with _storage_errors("delete", key):
            self._client.delete_object(Bucket=self._bucket, Key=key)


@contextmanager
def _storage_errors(operation: str, key: str) -> Iterator[None]:
    try:
        yield
    except (BotoCoreError, ClientError) as exc:
        logger.warning(
            "Storage %s failed for %s: %s", operation, _key_reference(key), _error_code(exc)
        )
        raise StorageUnavailableError() from exc


def _key_reference(key: str) -> str:
    """The key without its last segment, which holds the user's file name."""
    prefix, separator, _ = key.rpartition("/")
    return prefix if separator else UNSCOPED_KEY_REFERENCE


def _error_code(exc: BotoCoreError | ClientError) -> str:
    if isinstance(exc, ClientError):
        return str(exc.response.get("Error", {}).get("Code", UNKNOWN_ERROR_CODE))
    return type(exc).__name__


def _reveal(secret: SecretStr | None) -> str | None:
    return secret.get_secret_value() if secret is not None else None
