from typing import cast

from app.core.config import Settings
from app.integrations.storage.base import FileStorage
from app.integrations.storage.s3 import S3FileStorage, create_s3_client


def build_file_storage(settings: Settings) -> FileStorage | None:
    """The configured storage, or None when the S3 settings are not set."""
    if not settings.storage_configured:
        return None
    # storage_configured guarantees the bucket is set.
    return S3FileStorage(create_s3_client(settings), bucket=cast(str, settings.s3_bucket))
