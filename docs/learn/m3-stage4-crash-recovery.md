# Milestone 3, Stage 4 — Hard-Kill Crash Recovery Tests

## How It Works
`tests/test_crash.py` spawns `python -m server.ws_server` as a real OS
subprocess with a small `checkpoint_interval=7` (so both checkpoints and WAL
tails are exercised), applies randomized multi-transaction batches over
WebSockets, and **hard-kills** the process (`proc.kill()`, equivalent to
`kill -9` / `TerminateProcess`) across 4 consecutive crash-restart cycles.

After every restart, the test verifies:
1. Every acknowledged transaction survived (`seq == last_acked_seq`).
2. Retrying the last acknowledged `tx_id` returns `duplicate: true` and does
   not double-apply.
3. The recovered live view snapshot matches `SQLiteOracle` as an exact multiset.

## Why It Was Designed This Way
Unit-testing `DurableStore.close()` only tests *graceful* shutdown. Calling
`proc.kill()` on a live subprocess verifies that `fsync` before ACK, atomic
checkpoint replacement, and WAL replay actually hold up when the OS terminates
the process abruptly.

## Likely Interview Questions & Answers

**Q1: What happens during recovery if both `checkpoint.bin` and `ripple.wal` exist?**
> Recovery loads `checkpoint.bin` (at `last_seq = C`), reconstructs the base
> tables and live views, then scans `ripple.wal` (truncating any torn tail)
> and replays only records with `seq > C`.

**Q2: Why did we include `applied_tx_ids` inside the checkpoint snapshot?**
> If a client retries a `tx_id` after a checkpoint truncated the WAL and the
> server restarted, storing `applied_tx_ids` in the checkpoint guarantees
> idempotency still holds across checkpoints.
