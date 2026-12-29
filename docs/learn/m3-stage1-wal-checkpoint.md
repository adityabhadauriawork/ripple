# Milestone 3, Stage 1 — Write-Ahead Log (WAL) & Atomic Checkpoints

## How It Works
- **WAL (`server/wal.py`)**: Every committed transaction is framed as
  `[4-byte length][4-byte CRC32][UTF-8 JSON payload]`, flushed, and `fsync`ed
  to disk **before** acknowledging the client. On restart, `WriteAheadLog.recover`
  scans sequentially from byte 0; if the last record is truncated or fails its
  CRC32 check (a torn write from a sudden crash), recovery stops at the last
  good record and truncates the corrupt tail.
- **Atomic Checkpoint (`server/checkpoint.py`)**: Writes the full snapshot
  (with length + CRC32) to a temporary file `.checkpoint.bin.tmp.<pid>`,
  `fsync`s the temp file, atomically replaces `checkpoint.bin` with
  `os.replace()`, and `fsync`s the parent directory (on POSIX).

## Why It Was Designed This Way
1. **Why length + CRC32 per WAL record?** Without a length prefix you cannot
   detect a truncated write; without a CRC32 you cannot detect a partially
   flushed sector whose length happened to match.
2. **Why temp file + `fsync` + rename for checkpoints?** Overwriting
   `checkpoint.bin` in place risks leaving a half-written file on power loss or
   `kill -9`, destroying the previous valid checkpoint. Atomic rename guarantees
   you see either the complete old checkpoint or the complete new checkpoint,
   never a mix.

## Likely Interview Questions & Answers

**Q1: Why must you `fsync` the WAL *before* sending the ACK to the client?**
> If you ACK first and crash before `fsync`, the client believes its write is
> durable, but the OS page cache is lost on crash—violating durability (the D
> in ACID).

**Q2: What happens if the server crashes *after* `os.replace` of a new checkpoint, *before* resetting the WAL?**
> On restart, recovery loads the new checkpoint (at `last_seq = N`) and replays
> only WAL records with `seq > N`. Any older records still in the WAL are
> skipped harmlessly.
