"""Integration tests for Syncthing-safe watch_inbox auto-ingester."""

from __future__ import annotations

import os
from pathlib import Path
import time

from mehfil.config import Settings
from mehfil.ingestion.watch_inbox import is_syncthing_temp_or_hidden, scan_watch_inbox


def _backdate(path: Path, seconds: int = 20) -> None:
    ts = time.time() - seconds
    os.utime(path, (ts, ts))


async def test_watch_inbox_filters_syncthing_and_dedups(db_conn, tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    settings = Settings(watch_inbox_dir=str(inbox), watch_inbox_debounce_ms=500)

    valid_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    tmp_sync = inbox / ".syncthing.meme.png.tmp"
    tmp_sync.write_bytes(valid_bytes)
    _backdate(tmp_sync)

    tilde_sync = inbox / "~syncthing~clip.mp4.tmp"
    tilde_sync.write_bytes(valid_bytes)
    _backdate(tilde_sync)

    zero = inbox / "empty.png"
    zero.write_bytes(b"")
    _backdate(zero)

    bad_ext = inbox / "script.exe"
    bad_ext.write_bytes(b"MZ" + b"\x00" * 32)
    _backdate(bad_ext)

    fresh = inbox / "still_syncing.png"
    fresh.write_bytes(valid_bytes)  # fresh mtime -> debounced

    good = inbox / "ready_meme.png"
    good.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x11" * 64)
    _backdate(good)

    assert is_syncthing_temp_or_hidden(tmp_sync) is True
    assert is_syncthing_temp_or_hidden(tilde_sync) is True
    assert is_syncthing_temp_or_hidden(good) is False

    res1 = await scan_watch_inbox(db_conn, settings)
    assert res1["enqueued"] == 1
    assert res1["ignored"] == 5

    # Rescan skips already-queued SHA-256
    res2 = await scan_watch_inbox(db_conn, settings)
    assert res2["enqueued"] == 0
    assert res2["duplicates_skipped"] == 1
