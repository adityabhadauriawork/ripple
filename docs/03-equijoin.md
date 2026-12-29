# 03 — Inner Equi-Join Operator

## Algebraic Basis
Inner equi-join $\bowtie$ is **bilinear** over Z-sets (linear in each input
when the other is held fixed):

$$(A + \Delta A) \bowtie (B + \Delta B) - (A \bowtie B)
  = (\Delta A \bowtie B_{\text{old}})
  + (A_{\text{old}} \bowtie \Delta B)
  + (\Delta A \bowtie \Delta B)$$

Row weights multiply: if $a$ has weight $w_a$ and $b$ has weight $w_b$ with
matching join key, the joined row $a \Vert b$ receives weight $w_a \cdot w_b$.

## Implementation
- `ripple/operators/join.py` implements `EquiJoin(left_key, right_key, combine)`
  plus `EquiJoin.on_columns(left_cols, right_cols)`.
- Maintains hash indexes `_left_index` and `_right_index` mapping
  `join_key -> {row: weight}`.
- On `step(left_delta, right_delta)`:
  1. Groups both deltas by join key.
  2. Evaluates all three bilinear terms strictly against the **OLD** indexes.
  3. Updates both indexes, pruning zero-weight rows and empty key buckets.
- Complexity: proportional to the delta sizes times the average fanout per
  matched key, rather than $|A| \cdot |B|$.
