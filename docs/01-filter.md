# 01 — Filter Operator

## Algebraic Basis
Selection $\sigma_p$ is a **linear** operator on Z-sets:

$$\sigma_p(A + B) = \sigma_p(A) + \sigma_p(B)$$

Therefore, when a table changes from $A$ to $A + \Delta A$:

$$\Delta \sigma_p(A) = \sigma_p(A + \Delta A) - \sigma_p(A) = \sigma_p(\Delta A)$$

## Implementation
- `ripple/operators/filter.py` implements `Filter(predicate)`.
- Completely stateless: `step(delta)` iterates only over `delta.items()` and
  keeps `(row, weight)` entries where `predicate(row)` is truthy.
- Complexity: $O(|\Delta|)$ time and space, independent of total table size $|A|$.
