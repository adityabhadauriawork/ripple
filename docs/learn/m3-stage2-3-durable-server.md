# Milestone 3, Stages 2–3 — Durable Serial Writer & WebSocket Protocol

## How It Works
- **`DurableStore` (`server/store.py`)**:
  - Serializes all DDL and data mutations behind one writer lock.
  - Validates the whole transaction *before* appending to the WAL (`fsync`),
    then applies it to `ripple.Database`, records `tx_id -> seq`, and pushes
    view deltas into a bounded numbered history (`deque`).
  - Automatically triggers an atomic checkpoint every `checkpoint_interval`
    records and resets the WAL.
- **`RippleServer` (`server/ws_server.py`)**:
  - Speaks JSON over WebSockets: `ddl`, `apply`, `subscribe`, `checkpoint`,
    `status`.
  - Subscribers receive either a `snapshot` or a `resumed` message followed by
    exact numbered `delta`s `(last_seq + 1 .. cur_seq)` with no gaps or
    duplicates.
  - Each subscriber has a **bounded** `asyncio.Queue` drained by its own sender
    task. The writer uses `put_nowait()`; if a slow subscriber's queue fills
    up, it is evicted immediately (`1013`) so the writer never blocks.

## Why It Was Designed This Way
1. **Idempotent `tx_id`s**: Over a network, a client can lose the ACK after the
   server already `fsync`ed the WAL. Retrying with the same `tx_id` safely
   returns the original `seq` without double-inserting rows.
2. **Validate before WAL**: Rejecting bad deletes or invalid SQL *before*
   writing to the WAL ensures the WAL only ever contains valid committed
   transactions.
3. **Bounded per-subscriber queues**: Using `await ws.send()` inside the writer
   loop would let one stalled browser tab freeze the entire database.

## Likely Interview Questions & Answers

**Q1: How do you prevent a slow WebSocket client from slowing down database writes?**
> Decouple the writer from network I/O with a bounded per-subscriber queue.
> The writer pushes via non-blocking `put_nowait`; on `QueueFull`, the slow
> client is disconnected and recovers via a fresh snapshot when it reconnects.

**Q2: How does a reconnecting client avoid both gaps and duplicates?**
> Every committed transaction has a monotonic `seq`. The client tracks its last
> processed `seq` and sends `subscribe(view, last_seq)`. If `last_seq + 1` is
> still inside the server's ring buffer, the server replays exact deltas
> `last_seq + 1 .. cur_seq`; otherwise it sends a full snapshot at `cur_seq`.
