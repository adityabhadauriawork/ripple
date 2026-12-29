# Milestone 1, Stage 1 — Filter Operator

## How It Works
`Filter(predicate)` (`ripple/operators/filter.py`) keeps only the rows in an
incoming delta Z-set that satisfy `predicate(row)`, preserving their exact
weights (positive or negative).

For example, with `predicate = lambda r: r[1] > 100`:
- Insert `(1, 150)` (`+1`) → emits `(1, 150): +1`
- Update `(1, 150)` to `(1, 50)` (`{(1, 150): -1, (1, 50): +1}`) → emits
  `{(1, 150): -1}` (automatically retracts the row that left the filter!)
- Update `(2, 10)` to `(2, 20)` → emits empty Z-set `{}`

## Why It Was Designed This Way
Selection is **linear**: $\sigma_p(A + \Delta A) = \sigma_p(A) + \sigma_p(\Delta A)$.
Because of linearity, `Filter` needs **zero internal state**—it never stores
past rows. Its cost is $O(|\Delta|)$, proportional only to the size of the
change, whether the underlying table has 10 rows or 10 million rows.

## Likely Interview Questions & Answers

**Q1: Why doesn't `Filter` need to store any state?**
> Because filtering is linear over Z-sets: deciding whether a row passes a pure
> predicate depends only on that row itself, never on other rows in the table.
> Thus $\sigma_p(A + \Delta A) - \sigma_p(A) = \sigma_p(\Delta A)$.

**Q2: What happens when an UPDATE changes a row so that it stops matching the WHERE clause?**
> An update is encoded as `{old_row: -1, new_row: +1}`. `Filter` keeps
> `old_row: -1` (since `old_row` matched) and drops `new_row: +1` (since
> `new_row` does not match). Downstream, the `-1` cancels the old row out of
> the materialized view.

**Q3: Could a `Filter` predicate ever break linearity?**
> Yes—if the predicate were non-deterministic or impure (e.g. `random()`,
> `time.time()`, or reading external mutable state), a row could pass on insert
> and fail on delete, leaving a phantom row in the view forever. Predicates in
> incremental views must be pure functions of the row.
