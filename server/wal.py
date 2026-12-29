"""Write-ahead log with length prefix, CRC32 checksum, and fsync per record."""

from __future__ import annotations

import json
import os
import struct
import zlib
from pathlib import Path
from typing import Any

_HEADER_STRUCT = struct.Struct(">II")  # (payload_length, crc32)
_HEADER_SIZE = _HEADER_STRUCT.size


def fsync_directory(dir_path: Path) -> None:
    """Best-effort directory fsync (POSIX fsync on dir fd; no-op on Windows)."""
    if os.name == "nt":
        # Windows does not allow opening a directory with os.open() for fsync.
        return
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    fd = os.open(str(dir_path), flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class WriteAheadLog:
    """Append-only binary WAL: [4B length][4B crc32][JSON UTF-8 payload].

    Every `append()` flushes and fsyncs before returning so acknowledged
    transactions survive sudden process termination (kill -9).
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._file = open(self._path, "ab")

    @property
    def path(self) -> Path:
        return self._path

    def append(self, record: dict[str, Any]) -> None:
        """Write a framed record with length + CRC32 and fsync to disk."""
        payload = json.dumps(record, separators=(",", ":"), sort_keys=True).encode("utf-8")
        crc = zlib.crc32(payload) & 0xFFFFFFFF
        frame = _HEADER_STRUCT.pack(len(payload), crc) + payload
        self._file.write(frame)
        self._file.flush()
        os.fsync(self._file.fileno())

    def reset_empty(self) -> None:
        """Truncate the WAL to 0 bytes and fsync (called after a durable checkpoint)."""
        self._file.close()
        with open(self._path, "wb") as f:
            f.flush()
            os.fsync(f.fileno())
        fsync_directory(self._path.parent)
        self._file = open(self._path, "ab")

    def close(self) -> None:
        if not self._file.closed:
            self._file.close()

    @staticmethod
    def recover(path: Path) -> list[dict[str, Any]]:
        """Read all valid records from `path`, truncating any torn/corrupt tail.

        Stops at the first incomplete header, incomplete payload, or CRC32
        mismatch (as happens after a mid-write crash) and truncates the file
        to the last valid record boundary.
        """
        if not path.exists():
            return []

        records: list[dict[str, Any]] = []
        valid_offset = 0

        with open(path, "rb") as f:
            while True:
                header = f.read(_HEADER_SIZE)
                if not header:
                    break
                if len(header) < _HEADER_SIZE:
                    # Torn header at tail
                    break
                length, expected_crc = _HEADER_STRUCT.unpack(header)
                payload = f.read(length)
                if len(payload) < length:
                    # Torn payload at tail
                    break
                actual_crc = zlib.crc32(payload) & 0xFFFFFFFF
                if actual_crc != expected_crc:
                    # Corrupted record at tail
                    break
                try:
                    record = json.loads(payload.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    break
                if not isinstance(record, dict):
                    break
                records.append(record)
                valid_offset += _HEADER_SIZE + length

        file_size = path.stat().st_size
        if valid_offset < file_size:
            with open(path, "r+b") as f:
                f.truncate(valid_offset)
                f.flush()
                os.fsync(f.fileno())

        return records
