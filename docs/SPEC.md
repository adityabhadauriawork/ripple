# Ripple — Project Specification

Plan approved, with the changes below. This document replaces any earlier
instruction it conflicts with and is followed in every session.
Keep `docs/PROGRESS.md` updated (done, next, known bugs).

## Answers
- Assistant writes `ZSet`, the test harness, and all operators.
- `GroupBy` supports several aggregations at once (`COUNT(*)`, several `SUM`s).
- Use a local `.venv` with pinned dependency versions.

## Plan Fixes
- `GroupBy`: apply the WHOLE batch to a group's state first, then retract the old
  row and emit the new one once. Emit nothing if the output row is unchanged.
- Base tables reject deleting a row that is not there. Check the whole batch
  first and apply it all or not at all. Derived Z-sets may hold negatives.
- Benchmarks: give SQLite proper indexes, report median and p95, state the
  machine and method. Never tune the comparison to favour Ripple.

## Way of Working
- Project root is `C:\dev\RIPPLE`.
- Build Milestones 1 to 4 in order, without asking questions or waiting for
  approval. Record small choices in `docs/DECISIONS.md`.
- Stop only if something needs user action (an install, a password, an account)
  or a choice would delete work or change the architecture.
- After each stage: run all tests, fix failures at the root, never weaken or
  skip a test, commit, and update `docs/PROGRESS.md`.
- Never report something as working unless it was run.
- For each stage, write a short plain-English note in `docs/learn/`: how it
  works, why it was designed that way, and likely interview questions with
  answers.
- At the end of each milestone, give a short report with real test output, then
  continue.
- For every bug found, add a regression test.
- Build nothing outside the current milestone.

## Milestone 1: Delta Engine
Single-process delta engine (Python 3.12, standard library only in `ripple/`,
`pytest` and `hypothesis` for tests, type hints everywhere).
Values are non-null integers and strings; money is stored as integers.

- **Stage 0**: Setup, `ZSet`, `BaseTable`, `Accumulator`, SQLite test oracle,
  and Stage 0 property/unit tests.
- **Stage 1**: `Filter` (stateless linear operator).
- **Stage 2**: `Project` (stateless linear operator, weight coalescing).
- **Stage 3**: `EquiJoin` (stateful bilinear operator:
  $\Delta A \bowtie B_{\text{old}} + A_{\text{old}} \bowtie \Delta B + \Delta A \bowtie \Delta B$,
  both sides indexed by join key).
- **Stage 4**: `GroupBy` with `COUNT(*)` and multiple `SUM`s (batch-first
  state update, single retraction/emission, omit if unchanged, delete group at
  count 0).
- **Stage 5**: Composed pipeline tests against SQLite + `bench/` reporting
  median and p95 for 10k, 100k, and 1M rows (indexed SQLite, including cases
  where Ripple is slower).

## Milestone 2: SQL Front End (handwritten lexer, parser, planner)
- `CREATE TABLE` and `CREATE LIVE VIEW`.
- `SELECT` columns, `COUNT(*)`, `SUM`; `FROM` one table with optional `INNER`
  equi-joins; `WHERE` comparisons joined by `AND`; `GROUP BY`.
- No NULLs, outer joins, or subqueries. Reject unsupported SQL with a clear
  error; never guess.
- Test with randomly generated valid queries and data against SQLite.

## Milestone 3: Durable Server
- One writer applies transactions serially; each is atomic.
- Write-ahead log with length and CRC32 per record, `fsync` before acknowledging.
- Atomic checkpoints (temp file, `fsync`, rename, `fsync` directory).
- Transaction ids so a client retry is never applied twice.
- WebSocket JSON protocol: snapshot, then numbered deltas; reconnect resumes
  with no gap or duplicate, or sends a fresh snapshot.
- Slow subscribers must not block the writer.
- Crash tests: `kill -9` at random points, restart, compare with SQLite.
  Every acknowledged transaction must survive.
- The engine stays standard library only; the server may use a WebSocket library.

## Milestone 4: Web App
- React + TypeScript (Vite), Node + Express gateway, MongoDB only for users and
  saved dashboards. Authentication with hashed passwords.
- SQL editor, live tables and charts, operator graph, and a panel comparing
  measured delta time with measured full recomputation.
- A seeded order generator with a fraud-alert view for the demo.
- Docker Compose starts everything with one command. GitHub Actions runs tests.
- README with architecture diagram, limits, benchmarks, and demo steps.

## Later (do not start until user says)
Sharding, failure simulator, recursive queries, optimizer, ML.
