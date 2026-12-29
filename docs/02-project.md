# 02 — Project Operator

## Algebraic Basis
Bag projection $\pi_f$ maps every row $r$ to $f(r)$ and sums weights of rows
that collide on the same output tuple:

$$\pi_f(A)[y] = \sum_{f(x) = y} A[x]$$

Because summation distributes over pointwise addition, bag projection is
**linear** over Z-sets:

$$\pi_f(A + \Delta A) - \pi_f(A) = \pi_f(\Delta A)$$

## Implementation
- `ripple/operators/project.py` implements `Project(mapper)` and the
  convenience constructor `Project.columns(*indices)`.
- Completely stateless: `step(delta)` maps each `(row, weight)` and accumulates
  into an output dict, pruning any projected row whose summed weight hits `0`.
- Complexity: $O(|\Delta|)$ time and space.
