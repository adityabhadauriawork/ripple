# Ripple — Progress Log

## Done
- **Milestone 1 / Stage 0**: Repository setup, local `.venv` with pinned
  `pytest==9.2.0` and `hypothesis==6.179.0`, `ZSet`, `BaseTable` (atomic
  all-or-nothing batch validation), `Accumulator`, `UnaryOperator` /
  `BinaryOperator` protocols, `SQLiteOracle` (exact bag semantics), Hypothesis
  batch generators, and Stage 0 unit + property tests.
- **Milestone 1 / Stage 1**: `Filter` stateless linear operator, unit +
  linearity + SQLite oracle Hypothesis tests, `docs/01-filter.md`, and
  `docs/learn/m1-stage1-filter.md`.
- **Milestone 1 / Stage 2**: `Project` stateless linear operator with weight
  coalescing, unit + linearity + SQLite oracle Hypothesis tests,
  `docs/02-project.md`, and `docs/learn/m1-stage2-project.md`.
- **Milestone 1 / Stage 3**: `EquiJoin` stateful bilinear operator with
  dual-side key indexes and empty-bucket pruning, unit + dual-side/composite
  SQLite oracle Hypothesis tests, `docs/03-equijoin.md`, and
  `docs/learn/m1-stage3-equijoin.md`.
- **Milestone 1 / Stage 4**: `GroupBy` stateful operator (`Count()`, multiple
  `Sum(col)`s, batch-first updates, single retract/emit, omit if unchanged,
  empty-group deletion), unit + SQLite oracle Hypothesis tests,
  `docs/04-groupby.md`, and `docs/learn/m1-stage4-groupby.md`.
- **Milestone 1 / Stage 5**: Composed multi-operator pipeline tests against
  SQLite (`tests/test_pipeline.py`), 10k/100k/1M benchmark suite against
  indexed SQLite (`bench/run_benchmarks.py`), `docs/05-benchmarks.md`, and
  `docs/learn/m1-stage5-pipelines-and-benchmarks.md`.
- **Milestone 2 / Stages 1–2**: Handwritten SQL lexer, immutable AST, and
  recursive-descent parser (`ripple/sql/lexer.py`, `ast.py`, `parser.py`,
  `errors.py`) with 25 unit tests and `docs/learn/m2-stage1-2-lexer-parser.md`.
- **Milestone 2 / Stage 3**: SQL planner (`ripple/sql/planner.py`) and
  `Database` engine (`ripple/engine.py`) with 14 tests and
  `docs/learn/m2-stage3-planner-engine.md`.
- **Milestone 2 / Stage 4**: Randomized SQL query + multi-table data fuzzer
  against SQLite (`tests/test_sql_fuzz.py`, 85 total tests passing) and
  `docs/learn/m2-stage4-sql-fuzzing.md`.
- **Milestone 3 / Stage 1**: Binary WAL with length+CRC32+`fsync` and torn-tail
  recovery (`server/wal.py`), atomic checkpoints (`server/checkpoint.py`), 4
  tests, and `docs/learn/m3-stage1-wal-checkpoint.md`.
- **Milestone 3 / Stages 2–3**: `DurableStore` (`server/store.py`) with serial
  writer, `tx_id` idempotency across checkpoints/restarts, and bounded delta
  ring buffer + `RippleServer` (`server/ws_server.py`) WebSocket JSON protocol
  with snapshot/gapless-resume and slow-subscriber eviction (3 tests) +
  `docs/learn/m3-stage2-3-durable-server.md`.
- **Milestone 3 / Stage 4**: Hard-kill (`proc.kill()` / `kill -9`) multi-cycle
  crash recovery test against SQLite (`tests/test_crash.py`, 93 total tests
  passing) + `docs/learn/m3-stage4-crash-recovery.md`.
- **Milestone 4**: Node + Express gateway (`gateway/`) with `bcryptjs` auth,
  JWTs, MongoDB user/dashboard models, and WS proxy; React + TypeScript (Vite)
  dashboard (`web/`) with SQL editor, live tables/charts, SVG operator graph,
  and measured delta vs full-recompute panel; seeded order/fraud demo
  (`server/demo_seed.py` + `tests/test_demo_seed.py`); Docker Compose, GitHub
  Actions CI (`.github/workflows/ci.yml`), `README.md`, and
  `docs/learn/m4-web-app-and-architecture.md`.
- **Audit (M1–M4)**: Completed full security, correctness, and reliability
  audit (`docs/AUDIT.md`); fixed all 10 findings (A-01 through A-10) with
  regression tests; verified live E2E stack + engine restart, 10k/100k/1M
  benchmarks with memory usage, 10,000 Hypothesis stress examples (5k operators
  + 5k SQL fuzzer), and 100 random `kill -9` crash-recovery cycles vs SQLite.

## Next
- Await user go-ahead before starting LATER items (sharding, failure simulator,
  recursive queries, optimizer, ML).
- **Milestone 1 / Stage 3**: `EquiJoin` operator.
- **Milestone 1 / Stage 4**: `GroupBy` (`COUNT(*)`, multiple `SUM`s).
- **Milestone 1 / Stage 5**: Composed pipeline tests + `bench/` (10k, 100k, 1M
  rows vs. indexed SQLite).

## Known Bugs
- None.
