# Ripple — Architectural & Implementation Decisions

Small implementation choices made during development are recorded here so every
line of the engine can be explained and defended.

## Stage 0 — Z-Set, BaseTable, Accumulator, Oracle

- **Logical immutability for `ZSet`**: All algebraic operations (`+`, `-`, `-z`,
  `*`) return new `ZSet` instances rather than mutating in place. Cost is small
  for deltas and prevents subtle state-aliasing bugs in stateful operators
  (`EquiJoin`, `GroupBy`).
- **Validation boundary**: Row value validation (non-null `int` excluding `bool`,
  or `str`) and arity checks happen at `BaseTable.apply()`, while `ZSet` itself
  validates only that weights are non-bool `int`s. This keeps internal operator
  delta creation fast (important for 1M-row benchmarks) while still enforcing
  strict input invariants at the table boundary.
- **Same-batch insert + delete cancellation**: `ZSet.from_batch()` folds all
  inserts, deletes, and updates into a single net delta Z-set. Inserting and
  deleting the same row in one batch cancels to weight `0`, so `BaseTable.apply`
  treats it as a no-op even if the row did not previously exist.
- **Exact duplicate deletion in SQLite oracle**: Because standard SQL `DELETE`
  deletes all matching duplicate rows, `tests/oracle.py` deletes exact
  multiplicities via `WHERE rowid IN (SELECT rowid FROM t WHERE ... LIMIT ?)`
  and asserts `rowcount == -weight`.
- **Pinned dev dependencies**: `pytest==9.2.0` and `hypothesis==6.179.0` are
  pinned in `pyproject.toml` and installed in a local `.venv`.
- **Hypothesis `deadline=None` profile**: Configured in `tests/conftest.py`
  because Windows/OneDrive scheduling stalls triggered `DeadlineExceeded`
  (e.g. 535 ms vs 0.08 ms on replay) on otherwise sub-millisecond tests.
  Example counts and assertions are untouched.

## Stage 3 — EquiJoin

- **Composite keys and empty-bucket pruning**: `EquiJoin.on_columns` accepts
  either a single `int` column index or a `Sequence[int]` for composite keys.
  When all rows for a key reach weight `0`, the key bucket is deleted from
  `_left_index` / `_right_index` to prevent unbounded memory growth.

## Stage 4 — GroupBy

- **Always track `row_count` internally**: Even when `Count()` is not requested,
  slot 0 of each group's state tracks `row_count` so groups with `SUM == 0`
  remain alive while `row_count > 0` and are deleted when `row_count == 0`.
- **At least one key column**: `GroupBy` requires `len(key_cols) >= 1` so empty
  tables/groups never need SQL's special-case `(0, NULL)` global-aggregate row
  (values in Ripple are strictly non-null).

## Milestone 2 — SQL Front End

- **Strict non-null & no-guess policy**: `NULL`, outer/cross joins, `OR`,
  `DISTINCT`, `SELECT *`, subqueries, `HAVING`, `ORDER BY`, `LIMIT`, and
  non-equi `ON` conditions raise `SQLParseError` with exact character offset.
  Ambiguous columns, type mismatches, global aggregates without `GROUP BY`, and
  `GROUP BY` without aggregates raise `SQLPlanError`.
- **Live view initial catch-up**: `CREATE LIVE VIEW` immediately feeds existing
  base-table states into the new `ViewPlan` so views created after data load
  match SQLite right away.
- **Self-joins**: Supported via distinct table aliases (`FROM t a JOIN t b ON ...`).

## Milestone 3 — Durable Server

- **Engine stays stdlib-only**: All networking (`websockets==17.4`) and
  persistence (`server/wal.py`, `server/checkpoint.py`, `server/store.py`,
  `server/ws_server.py`) live in `server/`, leaving `ripple/` 100% standard
  library.
- **Directory `fsync` portability**: `fsync_directory()` opens the directory fd
  and calls `os.fsync()` on POSIX; on Windows (`os.name == "nt"`), directory
  fds cannot be opened with `os.open`, so `os.replace()` + file `fsync` is used.
- **Slow-subscriber eviction**: Each WebSocket subscriber has a bounded
  `asyncio.Queue` drained by its own sender task; `QueueFull` evicts the slow
  subscriber with WebSocket code `1013` so the single writer never blocks.
