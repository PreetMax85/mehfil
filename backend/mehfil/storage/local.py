"""Local filesystem blob storage with atomic writes, path-traversal guards, and range reads."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import hashlib
import mimetypes
import os
from pathlib import Path, PurePosixPath
import tempfile

from mehfil.storage.base import BlobMeta


def validate_storage_key(key: str) -> str:
    """Validate and normalize a relative POSIX storage key (blocking path traversal)."""
    if not key or "\x00" in key or "\\" in key:
        raise ValueError(f"Invalid storage key: {key!r}")
    if key.startswith("/"):
        raise ValueError(f"Storage key must be relative: {key!r}")
    parts = PurePosixPath(key).parts
    if not parts or any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"Unsafe storage key segment: {key!r}")
    return "/".join(parts)


class LocalDiskBlobStorage:
    """Store media blobs under a rooted directory with strict path confinement."""

    backend_name = "local"

    def __init__(self, root_dir: Path | str) -> None:
        self.root_dir = Path(root_dir).resolve()
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def resolve_key(self, key: str) -> Path:
        clean_key = validate_storage_key(key)
        target = (self.root_dir / clean_key).resolve()
        if not target.is_relative_to(self.root_dir) or target == self.root_dir:
            raise ValueError(f"Storage key escapes root directory: {key!r}")
        return target

    @staticmethod
    def _compute_etag(path: Path, size: int, mtime_ns: int) -> str:
        digest = hashlib.sha256(f"{path.name}:{size}:{mtime_ns}".encode("utf-8")).hexdigest()
        return f'"{digest[:32]}"'

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> BlobMeta:
        clean_key = validate_storage_key(key)
        target = self.resolve_key(clean_key)

        def _write() -> BlobMeta:
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".mehfil_", suffix=".tmp", dir=target.parent)
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp_name, target)
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            st = target.stat()
            return BlobMeta(
                key=clean_key,
                size_bytes=st.st_size,
                content_type=content_type,
                etag=f'"{hashlib.sha256(data).hexdigest()[:32]}"',
            )

        return await asyncio.to_thread(_write)

    async def put_file(
        self,
        key: str,
        src_path: Path,
        content_type: str = "application/octet-stream",
    ) -> BlobMeta:
        clean_key = validate_storage_key(key)
        target = self.resolve_key(clean_key)

        def _copy() -> BlobMeta:
            target.parent.mkdir(parents=True, exist_ok=True)
            hasher = hashlib.sha256()
            fd, tmp_name = tempfile.mkstemp(prefix=".mehfil_", suffix=".tmp", dir=target.parent)
            try:
                with open(src_path, "rb") as src, os.fdopen(fd, "wb") as dst:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        hasher.update(chunk)
                        dst.write(chunk)
                    dst.flush()
                    os.fsync(dst.fileno())
                os.replace(tmp_name, target)
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            st = target.stat()
            return BlobMeta(
                key=clean_key,
                size_bytes=st.st_size,
                content_type=content_type,
                etag=f'"{hasher.hexdigest()[:32]}"',
            )

        return await asyncio.to_thread(_copy)

    async def get_bytes(self, key: str) -> bytes:
        target = self.resolve_key(key)
        return await asyncio.to_thread(target.read_bytes)

    async def open_range(
        self,
        key: str,
        start: int,
        end: int,
        chunk_size: int = 65536,
    ) -> AsyncIterator[bytes]:
        if start < 0 or end < start:
            raise ValueError(f"Invalid byte range [{start}, {end}]")
        target = self.resolve_key(key)
        remaining = (end - start) + 1

        def _open_and_seek():
            fh = open(target, "rb")
            fh.seek(start)
            return fh

        fh = await asyncio.to_thread(_open_and_seek)
        try:
            while remaining > 0:
                to_read = min(chunk_size, remaining)
                chunk = await asyncio.to_thread(fh.read, to_read)
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk
        finally:
            await asyncio.to_thread(fh.close)

    async def stat(self, key: str) -> BlobMeta | None:
        clean_key = validate_storage_key(key)
        target = self.resolve_key(clean_key)

        def _stat() -> BlobMeta | None:
            try:
                st = target.stat()
            except FileNotFoundError:
                return None
            if not target.is_file():
                return None
            guessed, _ = mimetypes.guess_type(target.name)
            return BlobMeta(
                key=clean_key,
                size_bytes=st.st_size,
                content_type=guessed or "application/octet-stream",
                etag=self._compute_etag(target, st.st_size, st.st_mtime_ns),
            )

        return await asyncio.to_thread(_stat)

    async def exists(self, key: str) -> bool:
        return (await self.stat(key)) is not None

    async def delete(self, key: str) -> bool:
        target = self.resolve_key(key)

        def _unlink() -> bool:
            try:
                target.unlink()
                return True
            except FileNotFoundError:
                return False

        return await asyncio.to_thread(_unlink)
