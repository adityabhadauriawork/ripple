"""Milestone 3 Stage 1 tests: WAL framing, CRC32, torn-write recovery, and atomic checkpoints."""

from __future__ import annotations

from pathlib import Path

import pytest

from server.checkpoint import CheckpointCorruptError, load_checkpoint, save_checkpoint
from server.wal import WriteAheadLog


def test_wal_append_and_recover_roundtrip(tmp_path: Path) -> None:
    wal_path = tmp_path / "ripple.wal"
    wal = WriteAheadLog(wal_path)
    wal.append({"seq": 1, "tx_id": "t1", "kind": "ddl", "sql": "CREATE TABLE a (id INTEGER)"})
    wal.append({"seq": 2, "tx_id": "t2", "kind": "apply", "changes": {"a": [[[1], 1]]}})
    wal.close()

    records = WriteAheadLog.recover(wal_path)
    assert len(records) == 2
    assert records[0]["seq"] == 1
    assert records[1]["tx_id"] == "t2"


def test_wal_recovers_cleanly_from_truncated_tail(tmp_path: Path) -> None:
    wal_path = tmp_path / "ripple.wal"
    wal = WriteAheadLog(wal_path)
    wal.append({"seq": 1, "tx_id": "t1", "kind": "ddl", "sql": "CREATE TABLE a (id INTEGER)"})
    wal.close()

    valid_size = wal_path.stat().st_size
    # Simulate a crash mid-write of a second record (partial header + garbage).
    with open(wal_path, "ab") as f:
        f.write(b"\x00\x00\x00\x20\xde\xad\xbe\xefpartial")

    records = WriteAheadLog.recover(wal_path)
    assert len(records) == 1
    assert records[0]["seq"] == 1
    # Tail must be truncated back to the last valid record boundary.
    assert wal_path.stat().st_size == valid_size


def test_wal_recovers_cleanly_from_crc_corruption_at_tail(tmp_path: Path) -> None:
    wal_path = tmp_path / "ripple.wal"
    wal = WriteAheadLog(wal_path)
    wal.append({"seq": 1, "tx_id": "t1", "kind": "ddl", "sql": "CREATE TABLE a (id INTEGER)"})
    size_after_first = wal_path.stat().st_size
    wal.append({"seq": 2, "tx_id": "t2", "kind": "apply", "changes": {"a": [[[1], 1]]}})
    wal.close()

    # Flip one bit in the last byte of the second record.
    raw = bytearray(wal_path.read_bytes())
    raw[-1] ^= 0xFF
    wal_path.write_bytes(bytes(raw))

    records = WriteAheadLog.recover(wal_path)
    assert len(records) == 1
    assert records[0]["seq"] == 1
    assert wal_path.stat().st_size == size_after_first


def test_checkpoint_atomic_save_load_and_corruption_detection(tmp_path: Path) -> None:
    assert load_checkpoint(tmp_path) is None

    snap = {"last_seq": 5, "ddl_log": ["CREATE TABLE a (id INTEGER)"], "tables": {"a": [[[1], 1]]}}
    ckpt_path = save_checkpoint(tmp_path, snap)
    assert ckpt_path.exists()
    assert load_checkpoint(tmp_path) == snap

    # Overwrite with a newer snapshot atomically.
    snap2 = {"last_seq": 10, "ddl_log": ["CREATE TABLE a (id INTEGER)"], "tables": {"a": [[[1], 2]]}}
    save_checkpoint(tmp_path, snap2)
    assert load_checkpoint(tmp_path) == snap2

    # Corrupting checkpoint must be detected via CRC32.
    raw = bytearray(ckpt_path.read_bytes())
    raw[-2] ^= 0xAA
    ckpt_path.write_bytes(bytes(raw))
    with pytest.raises(CheckpointCorruptError):
        load_checkpoint(tmp_path)
