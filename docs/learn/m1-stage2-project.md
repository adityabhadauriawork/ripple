# Milestone 1, Stage 2 — Project Operator

## How It Works
`Project` (`ripple/operators/project.py`) applies a pure function (usually
selecting/reordering columns via `Project.columns(i, j, ...)`) to each row in
an incoming delta Z-set. When two different input rows map to the same output
row, their weights are **added together**, and if the sum is `0`, that entry is
removed.

Worked example (`Project.columns(1)` keeping only `label`):
- Input delta: `{(1, "a", 10): +1, (2, "a", 20): +1}` → output `{("a",): +2}`
- Update changing an unprojected column: `{(1, "a", 10): -1, (1, "a", 99): +1}`
  → both project to `("a",)` with weights `-1` and `+1`, which sum to `0` →
  output is empty `{}`!

## Why It Was Designed This Way
Under SQL **bag semantics** (keeping duplicates, i.e., `SELECT col` without
`DISTINCT`), projection is **linear** and therefore **stateless**. We never
need to remember the full table; we only process the delta in $O(|\Delta|)$
time.

Note the contrast with `SELECT DISTINCT` (set semantics): deduplication is
**non-linear** (deleting one copy of `"a"` only removes `"a"` from the output
if its total count drops from 1 to 0) and *would* require state!

## Likely Interview Questions & Answers

**Q1: Why is `SELECT col` stateless in DBSP, while `SELECT DISTINCT col` requires state?**
> Under bag semantics, each input row contributes its weight independently to
> its projected output row, so $\pi(A + \Delta A) = \pi(A) + \pi(\Delta A)$.
> Under set semantics (`DISTINCT`), you must know whether a row's count crossed
> the 0↔1 boundary, which depends on the accumulated state $A$.

**Q2: What happens if a batch updates a column that is NOT in the `SELECT` list?**
> The update arrives as `{old_row: -1, new_row: +1}`. Both rows project to the
> exact same output tuple, so their weights cancel (`-1 + 1 = 0`), and `Project`
> prunes the zero and emits an empty delta. Downstream operators do zero work.

**Q3: Why must `Project` sum weights instead of overwriting `out[projected] = weight`?**
> Overwriting would lose rows whenever two distinct input rows in the same
> batch share the same projected columns (or fail to cancel an update on an
> unprojected column), silently corrupting bag multiplicities.
