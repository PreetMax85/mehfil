"""Integration tests for LocalDiskBlobStorage (atomic writes, range reads, path guards)."""

from __future__ import annotations

from pathlib import Path

import pytest

from mehfil.storage import LocalDiskBlobStorage, validate_storage_key


async def test_local_storage_put_stat_get_range_delete(tmp_path: Path) -> None:
    storage = LocalDiskBlobStorage(tmp_path / "media")
    payload = bytes((i * 7 + 3) & 0xFF for i in range(4096))

    meta = await storage.put_bytes("blobs/ab/sample.bin", payload, content_type="application/octet-stream")
    assert meta.size_bytes == len(payload)
    assert meta.etag.startswith('"')
    assert await storage.exists("blobs/ab/sample.bin")

    fetched = await storage.get_bytes("blobs/ab/sample.bin")
    assert fetched == payload

    chunks = [c async for c in storage.open_range("blobs/ab/sample.bin", 100, 199, chunk_size=32)]
    assert b"".join(chunks) == payload[100:200]

    assert await storage.delete("blobs/ab/sample.bin") is True
    assert await storage.delete("blobs/ab/sample.bin") is False
    assert await storage.stat("blobs/ab/sample.bin") is None


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        "/etc/passwd",
        "../secret.txt",
        "blobs/../../etc/passwd",
        "blobs\\evil.png",
        "blobs/foo\x00bar.png",
        ".",
    ],
)
def test_validate_storage_key_blocks_traversal(bad_key: str) -> None:
    with pytest.raises(ValueError):
        validate_storage_key(bad_key)


async def test_local_storage_put_file(tmp_path: Path) -> None:
    src = tmp_path / "src.txt"
    src.write_bytes(b"hello mehfil storage")
    storage = LocalDiskBlobStorage(tmp_path / "root")
    meta = await storage.put_file("docs/hello.txt", src, content_type="text/plain")
    assert meta.size_bytes == 20
    assert await storage.get_bytes("docs/hello.txt") == b"hello mehfil storage"
