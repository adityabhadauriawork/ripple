# 05 — Milestone 1 Benchmarks

## Environment & Method
- **OS**: Windows-11-10.0.26300-SP0
- **CPU**: Intel64 Family 6 Model 154 Stepping 3, GenuineIntel (16 logical cores)
- **Python**: 3.12.4 (standard library only in `ripple/`)
- **SQLite**: 3.45.3 (in-memory `:memory:` with B-tree indexes + `ANALYZE`)
- **Timing**: `time.perf_counter()`, 2 warmup iterations (1 for heavy churn),
  reporting **median** and **p95** in milliseconds.
- **Command**: `PYTHONPATH=. .\.venv\Scripts\python.exe bench\run_benchmarks.py`

## Results

| Workload | Rows | Delta | Ripple med | Ripple p95 | SQLite med | SQLite p95 | Speedup |
|---|---:|---:|---:|---:|---:|---:|---:|
| Filter+GroupBy (delta=10) | 10,000 | 10 | 0.087 ms | 0.250 ms | 3.458 ms | 5.011 ms | 39.7x |
| Filter+GroupBy (delta=10) | 100,000 | 10 | 0.102 ms | 0.310 ms | 43.542 ms | 115.619 ms | 425.8x |
| Filter+GroupBy (delta=10) | 1,000,000 | 10 | 0.096 ms | 0.100 ms | 351.987 ms | 514.392 ms | 3,655.1x |
| Join+GroupBy (delta=10) | 10,000 | 10 | 0.178 ms | 0.196 ms | 11.156 ms | 11.790 ms | 62.5x |
| Join+GroupBy (delta=10) | 100,000 | 10 | 0.201 ms | 0.327 ms | 142.415 ms | 147.382 ms | 707.8x |
| Join+GroupBy (delta=10) | 1,000,000 | 10 | 0.223 ms | 0.235 ms | 1,976.205 ms | 2,054.670 ms | 8,865.9x |
| Bulk load 100% (Filter+GroupBy) | 100,000 | 100,000 | 154.157 ms | 156.427 ms | 235.659 ms | 236.881 ms | 1.5x |
| 50% churn query vs delta (Ripple slower) | 100,000 | 50,000 | 110.476 ms | 112.476 ms | 32.297 ms | 32.742 ms | **0.3x** |

## Takeaways
1. **Ripple scales with $|\Delta|$, not $|T|$**: Across a 100x growth in table
   size (10k → 1M rows), Ripple's small-delta latency stays flat (~0.1 ms for
   Filter+GroupBy, ~0.2 ms for Join+GroupBy), while indexed SQLite grows
   linearly to ~352 ms and ~1,976 ms.
2. **Where Ripple loses**: When a single batch mutates 50% of a 100k-row table
   (50k updates = 100k row entries in the delta Z-set: 50k deletes + 50k
   inserts), Python dict hashing and per-row interpreter loops take **110.5 ms**
   compared to SQLite's **32.3 ms** C-level indexed scan (**3.4x slower**).
   Incremental view maintenance wins when $|\Delta| \ll |T|$ and loses when
   churn approaches the full table size.
