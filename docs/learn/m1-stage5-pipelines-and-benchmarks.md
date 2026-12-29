# Milestone 1, Stage 5 — Composed Pipelines & Benchmarks

## How It Works
Because every operator consumes `ZSet` deltas and produces `ZSet` deltas,
operators compose directly like Unix pipes:

```text
orders_delta    -> Filter -> \
                              EquiJoin -> GroupBy -> Filter (HAVING) -> Project -> Accumulator
customers_delta ->           /
```

Notice that `Filter` even works **downstream** of `GroupBy` (acting as SQL's
`HAVING` clause): when `GroupBy` retracts an old aggregate row (`-1`) and emits
a new one (`+1`), `Filter` drops whichever one fails the `HAVING` predicate and
passes the other through.

## Why Benchmarks Include Losses
Incremental view maintenance is not magic—it trades **memory** (storing join
indexes and group states) and **per-delta overhead** (Python dicts, retractions)
for **$O(|\Delta|)$ update time**.
- When 10 rows change in a 1M-row table, Ripple is **3,655x–8,866x faster** than
  rerunning the query in indexed SQLite.
- When 50% of a 100k-row table changes in one batch (50k updates = 100k delta
  entries), Ripple is **3.4x slower** than SQLite's C-level full recomputation.

## Likely Interview Questions & Answers

**Q1: Why does `HAVING` work as a plain stateless `Filter` after `GroupBy`?**
> Because `GroupBy` emits standard Z-set deltas (`old_group: -1`, `new_group: +1`).
> If a group's total crosses the `HAVING` threshold upward, `Filter` drops the
> old `-1` and passes the new `+1`. If it drops below the threshold, `Filter`
> passes the old `-1` (retracting it) and drops the new `+1`.

**Q2: What is the crossover point where full recomputation beats incremental maintenance?**
> Roughly when $|\Delta|$ becomes a significant fraction of $|T|$ (here around
> 15%–25% for pure Python vs. C SQLite), because an update generates *two*
> delta entries (`-1` old, `+1` new) and Python dict overhead per row is higher
> than a tight C scan.

**Q3: Why did we give SQLite indexes and run `ANALYZE` in the benchmark?**
> Comparing an incremental engine against an unindexed full table scan is a
> strawman. Giving SQLite proper B-tree indexes and `ANALYZE` measures the real
> benefit of incrementalization over a well-tuned traditional engine.
