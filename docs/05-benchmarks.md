# 05 — Milestone 1 Benchmarks

## Environment & Method
- **OS**: Windows-11-10.0.26300-SP0
- **CPU**: Intel64 Family 6 Model 154 Stepping 3, GenuineIntel (16 logical cores)
- **Python**: 3.12.4 (standard library only in `ripple/`)
- **SQLite**: 3.45.3 (in-memory `:memory:` with B-tree indexes + `ANALYZE`)
- **Timing**: `time.perf_counter()`, 2 warmup iterations (1 for heavy churn),
  reporting **median** and **p95** in milliseconds.
- **Command**: `PYTHONPATH=. .\.venv\Scripts\python.exe bench\run_benchmarks.py`

## Results (with Memory Usage)

**What each timer includes:**
- **Small-delta Ripple (`Filter+GroupBy`, `Join+GroupBy`)**: In-memory operator
  `step(delta)` only (excludes WAL/WS).
- **Small-delta SQLite**: In-memory indexed `UPDATE` + full query `fetchall()`.
- **50% churn**: Ripple = in-memory `step(delta)`; SQLite = full query `fetchall()`
  only (50k `UPDATE`s excluded).
- **E2E WAL+WS**: Full client WebSocket `apply` → server validation → WAL
  `append` + disk `os.fsync()` → incremental view step → subscriber WebSocket
  `delta` received.

| Workload | Rows | Delta | Ripple med | Ripple p95 | SQLite med | SQLite p95 | Speedup | Ripple Heap | Process RSS |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Filter+GroupBy (delta=10) | 10,000 | 10 | 0.048 ms | 0.086 ms | 2.595 ms | 2.789 ms | 54.0x | 0.00 MB | 37.4 MB |
| Filter+GroupBy (delta=10) | 100,000 | 10 | 0.069 ms | 0.087 ms | 29.533 ms | 37.697 ms | 427.4x | 0.00 MB | 57.4 MB |
| Filter+GroupBy (delta=10) | 1,000,000 | 10 | 0.063 ms | 0.086 ms | 324.699 ms | 362.133 ms | 5,153.9x | 0.00 MB | 253.2 MB |
| Join+GroupBy (delta=10) | 10,000 | 10 | 0.141 ms | 0.194 ms | 8.182 ms | 10.448 ms | 58.1x | 0.99 MB | 56.5 MB |
| Join+GroupBy (delta=10) | 100,000 | 10 | 0.203 ms | 0.291 ms | 135.959 ms | 179.112 ms | 671.1x | 7.35 MB | 74.2 MB |
| Join+GroupBy (delta=10) | 1,000,000 | 10 | 0.172 ms | 0.247 ms | 1,670.740 ms | 1,673.339 ms | 9,724.9x | 75.57 MB | 397.1 MB |
| Bulk load 100% (Filter+GroupBy) | 100,000 | 100,000 | 81.650 ms | 105.191 ms | 209.760 ms | 216.553 ms | 2.6x | 8.75 MB | 98.1 MB |
| **50% churn query vs delta (Ripple slower)** | **100,000** | **50,000** | **49.106 ms** | **50.087 ms** | **28.720 ms** | **30.287 ms** | **0.6x** | **8.75 MB** | **75.5 MB** |

### End-to-End Latency (Client WS Write → WAL `fsync` → Live Subscriber WS Delta)

| Workload | Rows | Delta | Ack med | E2E med | E2E p95 |
|---|---:|---:|---:|---:|---:|
| WS apply + WAL fsync + WS delta | 10,000 | 10 | 3.050 ms | 3.056 ms | 3.585 ms |
| WS apply + WAL fsync + WS delta | 100,000 | 10 | 3.173 ms | 3.179 ms | 4.719 ms |
| WS apply + WAL fsync + WS delta | 1,000,000 | 10 | 3.262 ms | 3.266 ms | 3.675 ms |

## Takeaways
1. **Ripple scales with $|\Delta|$, not $|T|$**: Across a 100x growth in table
   size (10k → 1M rows), Ripple's small-delta operator latency stays flat
   (`0.048–0.069 ms` for `Filter+GroupBy`, `0.141–0.203 ms` for `Join+GroupBy`),
   while indexed SQLite grows linearly to `324.7 ms` and `1,670.7 ms`. Even
   including full WebSocket round-trip and disk WAL `fsync`, end-to-end latency
   stays flat at `3.06–3.27 ms` from 10k to 1M rows.
2. **Memory trade-off**: Stateless `Filter` + small-group `GroupBy` retains
   `< 0.01 MB`, while stateful `EquiJoin` retains `75.57 MB` of Python hash
   indexes at 1M rows to achieve `0.172 ms` incremental join updates.
3. **Where Ripple loses**: When a single batch mutates 50% of a 100k-row table
   (50k updates = 100k delta Z-set entries: 50k deletes + 50k inserts), Python
   dict hashing and per-row interpreter loops take **49.1 ms** median
   (**50.1 ms** p95) compared to SQLite's **28.7 ms** median (**30.3 ms** p95)
   C-level indexed scan (**1.7x slower**, `0.6x`). Incremental view maintenance
   wins when $|\Delta| \ll |T|$ and loses when churn approaches the full table
   size.
