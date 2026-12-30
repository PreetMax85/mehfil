"""Factory for creating the configured BlobStorage backend."""

from __future__ import annotations

from mehfil.config import Settings
from mehfil.storage.base import BlobStorage
from mehfil.storage.local import LocalDiskBlobStorage
from mehfil.storage.s3 import S3BlobStorage


def create_blob_storage(settings: Settings) -> BlobStorage:
    """Instantiate LocalDiskBlobStorage (default) or S3BlobStorage from settings."""
    if settings.normalized_storage_backend == "local":
        return LocalDiskBlobStorage(settings.local_storage_path)
    return S3BlobStorage(
        bucket=settings.s3_bucket,
        endpoint_url=settings.s3_endpoint_url,
        region_name=settings.s3_region,
        access_key_id=settings.s3_access_key_id,
        secret_access_key=settings.s3_secret_access_key,
    )
