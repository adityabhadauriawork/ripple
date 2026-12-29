# Milestone 1, Stage 4 — GroupBy Operator (`COUNT(*)` and `SUM`)

## How It Works
`GroupBy` (`ripple/operators/groupby.py`) keeps one small state vector per
active group key: `[row_count, sum_0, sum_1, ...]`.

When a batch arrives:
1. **Batch-first folding**: Every `(row, weight)` in `delta` updates its
   group's batch delta (`d_count += weight`, `d_sum += weight * row[col]`).
2. **One transition per affected group**:
   - Compute `old_row` (if the group existed) and `new_state = old_state + d`.
   - If `new_state[0] == 0`, delete the group (`new_row = None`).
   - If `old_row == new_row`, emit **nothing**.
   - Otherwise, emit `{old_row: -1}` (if it existed) and `{new_row: +1}` (if it
     still exists).

Worked example (`SELECT region, COUNT(*), SUM(cents) GROUP BY region`):
- Old group `"east"`: `count=2, sum=500` → output row `("east", 2, 500)`.
- Batch inserts `("east", 100)` (`+1`) and deletes `("east", 200)` (`-1`).
- Whole batch delta for `"east"`: `d_count = 0`, `d_sum = -100`.
- New state: `count=2, sum=400`.
- Emits **once**: `{("east", 2, 500): -1, ("east", 2, 400): +1}`.

## Why It Was Designed This Way
1. **Batch-first avoids redundant churn**: Processing row-by-row would emit
   intermediate retractions/insertions for every row in the same batch.
   Folding the whole batch first guarantees at most one `-1` and one `+1` per
   affected group.
2. **Always tracking `row_count`**: Even when the query only asks for `SUM(x)`,
   you cannot tell whether a group with `sum == 0` is empty or still has rows
   (e.g. `+5` and `-5`). Tracking `row_count` solves this cleanly in $O(1)$
   extra space per group.
3. **Why `COUNT` and `SUM` are easy to maintain incrementally**: Both are
   **invertible** (abelian group) aggregates—deleting a row simply subtracts
   its weight / value. (By contrast, `MIN` and `MAX` are *not* invertible and
   would require a sorted structure per group.)

## Likely Interview Questions & Answers

**Q1: Why must `GroupBy` track `row_count` even if the query only computes `SUM(x)`?**
> Because `SUM(x) == 0` does not mean the group is empty—it could contain rows
> `(+5)` and `(-5)` or `(0)`. Without `row_count`, you wouldn't know when to
> delete the group vs. emit `(group, 0)`.

**Q2: What happens if a batch inserts `(a, 0)` into a `SELECT k, SUM(x) GROUP BY k` view where group `a` already has `SUM(x) = 10`?**
> `row_count` increases internally from `1` to `2`, so the group stays alive if
> one row is later deleted. Because `old_row == ("a", 10) == new_row`, `GroupBy`
> emits **nothing** downstream!

**Q3: Why is `GroupBy` stateful, and what is its time complexity per batch?**
> You must know the previous aggregate value to retract `old_row` and compute
> `new_row`. Because we index states by group key, each batch takes $O(|\Delta|)$
> time—independent of both the total table size and the total number of groups.
