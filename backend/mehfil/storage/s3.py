"""S3 / Cloudflare R2 compatible blob storage backend using boto3."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import hashlib
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError

from mehfil.storage.base import BlobMeta
from mehfil.storage.local import validate_storage_key


class S3BlobStorage:
    """Async wrapper over boto3 S3 client supporting AWS S3 and Cloudflare R2."""

    backend_name = "s3"

    def __init__(
        self,
        *,
        bucket: str,
        endpoint_url: str = "",
        region_name: str = "auto",
        access_key_id: str = "",
        secret_access_key: str = "",
    ) -> None:
        if not bucket:
            raise ValueError("S3_BUCKET must be configured when STORAGE_BACKEND is s3/r2.")
        self.bucket = bucket
        kwargs: dict[str, Any] = {"region_name": region_name or "auto"}
        if endpoint_url:
            kwargs["endpoint_url"] = endpoint_url
        if access_key_id and secret_access_key:
            kwargs["aws_access_key_id"] = access_key_id
            kwargs["aws_secret_access_key"] = secret_access_key
        self._client = boto3.client("s3", **kwargs)

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> BlobMeta:
        clean_key = validate_storage_key(key)

        def _put() -> BlobMeta:
            resp = self._client.put_object(
                Bucket=self.bucket,
                Key=clean_key,
                Body=data,
                ContentType=content_type,
            )
            etag = resp.get("ETag") or f'"{hashlib.sha256(data).hexdigest()[:32]}"'
            return BlobMeta(
                key=clean_key,
                size_bytes=len(data),
                content_type=content_type,
                etag=etag,
            )

        return await asyncio.to_thread(_put)

    async def put_file(
        self,
        key: str,
        src_path: Path,
        content_type: str = "application/octet-stream",
    ) -> BlobMeta:
        data = await asyncio.to_thread(src_path.read_bytes)
        return await self.put_bytes(key, data, content_type=content_type)

    async def get_bytes(self, key: str) -> bytes:
        clean_key = validate_storage_key(key)

        def _get() -> bytes:
            resp = self._client.get_object(Bucket=self.bucket, Key=clean_key)
            body = resp["Body"]
            try:
                return bytes(body.read())
            finally:
                body.close()

        return await asyncio.to_thread(_get)

    async def open_range(
        self,
        key: str,
        start: int,
        end: int,
        chunk_size: int = 65536,
    ) -> AsyncIterator[bytes]:
        if start < 0 or end < start:
            raise ValueError(f"Invalid byte range [{start}, {end}]")
        clean_key = validate_storage_key(key)

        def _open() -> Any:
            resp = self._client.get_object(
                Bucket=self.bucket,
                Key=clean_key,
                Range=f"bytes={start}-{end}",
            )
            return resp["Body"]

        body = await asyncio.to_thread(_open)
        try:
            while True:
                chunk = await asyncio.to_thread(body.read, chunk_size)
                if not chunk:
                    break
                yield chunk
        finally:
            await asyncio.to_thread(body.close)

    async def stat(self, key: str) -> BlobMeta | None:
        clean_key = validate_storage_key(key)

        def _head() -> BlobMeta | None:
            try:
                resp = self._client.head_object(Bucket=self.bucket, Key=clean_key)
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code", "")
                if code in ("404", "NoSuchKey", "NotFound"):
                    return None
                raise
            return BlobMeta(
                key=clean_key,
                size_bytes=int(resp.get("ContentLength", 0)),
                content_type=str(resp.get("ContentType") or "application/octet-stream"),
                etag=str(resp.get("ETag") or '""'),
            )

        return await asyncio.to_thread(_head)

    async def exists(self, key: str) -> bool:
        return (await self.stat(key)) is not None

    async def delete(self, key: str) -> bool:
        clean_key = validate_storage_key(key)
        existed = await self.exists(clean_key)
        if not existed:
            return False
        await asyncio.to_thread(
            self._client.delete_object,
            Bucket=self.bucket,
            Key=clean_key,
        )
        return True
