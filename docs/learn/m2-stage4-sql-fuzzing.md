# Milestone 2, Stage 4 — Randomized SQL Query & Data Fuzzing

## How It Works
`tests/test_sql_fuzz.py` uses Hypothesis to generate **both** random valid SQL
queries and random multi-table mutation sequences, then executes both against
Ripple (`Database`) and `SQLiteOracle`:

- 0, 1, or 2 chained `INNER JOIN`s (with optional aliases and swapped `ON` sides)
- 0–3 `WHERE` comparisons joined by `AND` (`=`, `!=`, `<>`, `<`, `<=`, `>`, `>=`,
  comparing columns to literals and columns to columns)
- Plain projections or `GROUP BY` with `COUNT(*)` and multiple `SUM`s in
  shuffled `SELECT` column order
- Creating the live view either before the first batch or *after* the first
  batch (verifying initial catch-up materialization)

After every single batch, `oracle.assert_matches(db.view_state(...), sql)`
verifies exact multiset equivalence against SQLite.

## Why It Was Designed This Way
Hand-written unit tests only test the edge cases you remembered to think of.
Differential fuzzing against SQLite automatically explores weird combinations
(like `SELECT SUM(t1.v1), t2.grp, COUNT(*) ... GROUP BY t2.grp, t1.tag` with
3-way joins and simultaneous multi-table deletes) and shrinks any failure to a
minimal counterexample.

## Likely Interview Questions & Answers

**Q1: Why is differential testing against SQLite so effective for a database engine?**
> SQLite is a battle-tested reference implementation of SQL. By generating
> random schemas, queries, and update streams and asserting exact multiset
> equality after every transaction, any subtle bug in the lexer, parser,
> planner, or incremental operators surfaces immediately with a reproducible
> minimal failing case.
