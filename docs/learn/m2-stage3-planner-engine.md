# Milestone 2, Stage 3 — SQL Planner & Database Engine

## How It Works
- **Planner (`ripple/sql/planner.py`)**: Takes a parsed `SelectStmt` and the
  table catalog (`TableSchema`), resolves every table alias and column
  reference to its exact tuple index, type-checks all `WHERE` comparisons,
  `JOIN ON` keys, and `SUM` inputs, and compiles the query into a chain of
  Milestone 1 operators:
  `TableScan(s) -> EquiJoin(s) -> Filter (WHERE) -> GroupBy -> Project (SELECT)`.
- **Database (`ripple/engine.py`)**: Owns base tables and live views.
  - `execute_ddl()` handles `CREATE TABLE` and `CREATE LIVE VIEW`. When a view
    is created on non-empty tables, it immediately catches up by feeding each
    referenced table's current state as its initial delta.
  - `apply(changes)` validates every table's row types and non-negative
    multiplicities **before** mutating anything (atomic across all tables),
    then steps every affected live view and returns their output deltas.

## Why It Was Designed This Way
1. **Strict type & ambiguity checks at plan time**: Catching `cents = 'abc'`,
   `SUM(region)`, or ambiguous `id` across a join at `CREATE LIVE VIEW` time
   prevents runtime crashes or silent SQLite-style type coercion mismatches.
2. **Final `Project` after `GroupBy`**: `GroupBy` always outputs
   `(*group_keys, *aggregates)`, while SQL allows arbitrary `SELECT` column
   order like `SELECT SUM(o.cents), c.region, COUNT(*)`. Appending a stateless
   `Project` handles any column ordering cleanly.

## Likely Interview Questions & Answers

**Q1: How does a self-join like `FROM edges e1 INNER JOIN edges e2 ON e1.dst = e2.src` work incrementally?**
> Both sides pull deltas from the same base table `edges`, so `EquiJoin.step(d_edges, d_edges)`
> computes $\Delta E \bowtie E_{\text{old}} + E_{\text{old}} \bowtie \Delta E + \Delta E \bowtie \Delta E$.
> The $\Delta E \bowtie \Delta E$ term ensures two-hop paths formed by two edges
> inserted in the *same* batch appear immediately!

**Q2: What happens if a `CREATE LIVE VIEW` is executed after rows are already in the base tables?**
> `Database.execute_ddl` feeds each referenced table's current `state` as the
> view's initial delta (`plan.step(initial_deltas)`), so the view's `Accumulator`
> immediately matches a full query over the existing data.
