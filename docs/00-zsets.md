# 00 — Z-Sets, Base Tables, and the Integrator

## Why Z-sets ($\mathbb{Z}$-relations)?

A normal SQL table with bag semantics is a map from rows to **non-negative**
integers ($\mathbb{N}$): a row appears 0, 1, 2, … times. The problem with
$\mathbb{N}$ is that it has no additive inverses—you cannot represent a
deletion as a value in the same data structure.

DBSP generalizes relations to **Z-sets**: finite maps from rows to integers
$\mathbb{Z}$, with **zero weights always omitted** (canonical sparse form):

- **Insert** row $r$: $\{r \mapsto +1\}$
- **Delete** row $r$: $\{r \mapsto -1\}$
- **Update** $r_{\text{old}} \to r_{\text{new}}$: $\{r_{\text{old}} \mapsto -1,\; r_{\text{new}} \mapsto +1\}$
- **Same-batch cancel** (insert + delete of $r$): weight sums to $0$, so $r$ is removed.

Because Z-sets form an **abelian group** under pointwise addition (`+`, `-`,
`0`), every change between two database states $A_{\text{old}}$ and
$A_{\text{new}}$ is simply their difference:

$$\Delta A = A_{\text{new}} - A_{\text{old}}, \qquad A_{\text{new}} = A_{\text{old}} + \Delta A$$

## Key Design Points in Stage 0

1. **Logical immutability (`ripple/zset.py`)**: Every algebraic operation
   (`+`, `-`, `-z`, `*`) returns a new `ZSet` and never mutates operands.
   This eliminates aliasing bugs when stateful operators store previous states.
2. **Sparse zero-pruning invariant**: `ZSet` never stores `weight == 0`.
   As a result, `len(z)` is the exact number of changed/present distinct rows,
   `bool(z)` is `False` iff the Z-set is the zero identity, and equality (`==`)
   is simply dict equality.
3. **Strict base tables vs. general derived Z-sets (`ripple/table.py`,
   `ripple/accumulator.py`)**:
   - `BaseTable.apply(delta)` validates row types (non-null `int` / `str`,
     excluding `bool`), optional arity, and checks `current_weight + delta >= 0`
     across the **entire batch** before mutating state (all-or-nothing).
   - `Accumulator` (DBSP's integrator $I$) allows negative weights so derived
     intermediate streams can hold arbitrary Z-sets.
4. **Bag-accurate SQLite oracle (`tests/oracle.py`)**: SQLite's plain
   `DELETE FROM t WHERE ...` removes *all* duplicate copies of a row. The
   oracle instead deletes exact multiplicities using
   `DELETE FROM t WHERE rowid IN (SELECT rowid FROM t WHERE ... LIMIT ?)` and
   verifies `cursor.rowcount` matches the requested deletion count.
