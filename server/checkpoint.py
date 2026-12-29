"""Atomic checkpoint persistence: temp file -> fsync -> atomic rename -> fsync dir."""

from __future__ import annotations

import json
import os
import struct
import zlib
from pathlib import Path
from typing import Any

from server.wal import fsync_directory

_HEADER_STRUCT = struct.Struct(">II")  # (length, crc32)
CHECKPOINT_FILENAME = "checkpoint.bin"


class CheckpointCorruptError(ValueError):
    """Raised if an existing checkpoint file fails CRC32 or JSON validation."""


def save_checkpoint(data_dir: Path, snapshot: dict[str, Any]) -> Path:
    """Atomically write `snapshot` to `data_dir/checkpoint.bin`.

    Protocol:
    1. Write framed [length][crc32][json] to a temp file in the same directory.
    2. Flush and fsync the temp file.
    3. Atomically replace `checkpoint.bin` with the temp file via `os.replace`.
    4. Fsync the parent directory.
    """
    data_dir.mkdir(parents=True, exist_ok=True)
    target = data_dir / CHECKPOINT_FILENAME
    tmp = data_dir / f".{CHECKPOINT_FILENAME}.tmp.{os.getpid()}"

    payload = json.dumps(snapshot, separators=(",", ":"), sort_keys=True).encode("utf-8")
    crc = zlib.crc32(payload) & 0xFFFFFFFF
    frame = _HEADER_STRUCT.pack(len(payload), crc) + payload

    with open(tmp, "wb") as f:
        f.write(frame)
        f.flush()
        os.fsync(f.fileno())

    os.replace(tmp, target)
    fsync_directory(data_dir)
    return target


def load_checkpoint(data_dir: Path) -> dict[str, Any] | None:
    """Load and verify `data_dir/checkpoint.bin`, returning None if absent."""
    target = data_dir / CHECKPOINT_FILENAME
    if not target.exists():
        return None

    raw = target.read_bytes()
    if len(raw) < _HEADER_STRUCT.size:
        raise CheckpointCorruptError("Checkpoint file is truncated")
    length, expected_crc = _HEADER_STRUCT.unpack_from(raw, 0)
    payload = raw[_HEADER_STRUCT.size :]
    if len(payload) != length:
        raise CheckpointCorruptError(
            f"Checkpoint length mismatch: header={length}, actual={len(payload)}"
        )
    actual_crc = zlib.crc32(payload) & 0xFFFFFFFF
    if actual_crc != expected_crc:
        raise CheckpointCorruptError(
            f"Checkpoint CRC32 mismatch: expected={expected_crc:#x}, actual={actual_crc:#x}"
        )
    obj = json.loads(payload.decode("utf-8"))
    if not isinstance(obj, dict):
        raise CheckpointCorruptError("Checkpoint payload must be a JSON object")
    return obj
