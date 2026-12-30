"""Pluggable async BlobStorage protocol for Mehfil."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class BlobMeta:
    """Metadata returned by blob storage writes and stat operations."""

    key: str
    size_bytes: int
    content_type: str
    etag: str


@runtime_checkable
class BlobStorage(Protocol):
    """Async interface implemented by LocalDiskBlobStorage and S3BlobStorage."""

    backend_name: str

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> BlobMeta: ...

    async def put_file(
        self,
        key: str,
        src_path: Path,
        content_type: str = "application/octet-stream",
    ) -> BlobMeta: ...

    async def get_bytes(self, key: str) -> bytes: ...

    def open_range(
        self,
        key: str,
        start: int,
        end: int,
        chunk_size: int = 65536,
    ) -> AsyncIterator[bytes]: ...

    async def stat(self, key: str) -> BlobMeta | None: ...

    async def exists(self, key: str) -> bool: ...

    async def delete(self, key: str) -> bool: ...
