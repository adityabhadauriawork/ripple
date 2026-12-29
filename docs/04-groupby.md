# 04 — GroupBy Operator (`COUNT(*)` and Multiple `SUM`s)

## Design
`GroupBy` (`ripple/operators/groupby.py`) maintains a per-group state table
`group_key -> [row_count, sum_0, sum_1, ...]`.

- `row_count` is **always** tracked internally (even if `Count()` is not in the
  selected aggregates) so a group with `SUM == 0` and `row_count > 0` stays
  alive, while a group whose `row_count` drops to `0` is deleted.
- On `step(delta)`:
  1. Folds the **entire** batch into per-group deltas first.
  2. Updates each affected group's state once (or deletes it if `row_count == 0`).
  3. Emits at most one retraction (`old_row: -1`) and one emission
     (`new_row: +1`). If `old_row == new_row`, emits nothing.
- Complexity: $O(|\Delta|)$ time per step, independent of total group count or
  total table size.
