# Milestone 1, Stage 0 — Z-Sets, Base Tables, and the Integrator

## How It Works
A **Z-set** (`ripple/zset.py`) is a dictionary mapping each row (a tuple of
`int` or `str`) to a **non-zero integer weight**. Inserts have weight `+1`,
deletes have weight `-1`, and updates are simply `{old_row: -1, new_row: +1}`.
Whenever two weights for the same row sum to `0`, that entry is removed.

- **`BaseTable`** (`ripple/table.py`) represents a real input table whose row
  counts can never go negative. `apply(delta)` validates the **entire batch**
  first (types, arity, and `current_weight + delta >= 0`) and applies it
  all-or-nothing.
- **`Accumulator`** (`ripple/accumulator.py`) adds a stream of deltas over time
  (`state = state + delta`). Unlike `BaseTable`, it permits negative weights
  for derived intermediate streams.

## Why It Was Designed This Way
1. **Abelian group structure**: Using $\mathbb{Z}$ (integers) instead of
   $\mathbb{N}$ (non-negative counts) gives every state an additive inverse.
   That lets us represent both full tables and changes (deltas) with the exact
   same type, and write $\Delta A = A_{\text{new}} - A_{\text{old}}$.
2. **Sparse zero-pruning**: Removing weight-0 entries keeps `ZSet` canonical.
   `a == b` is a simple dict comparison, `len(z)` is the exact count of active
   rows, and dead rows never leak memory.
3. **Logical immutability**: Operations return new `ZSet`s instead of mutating
   in place, preventing accidental aliasing when stateful operators store past
   states.

## Likely Interview Questions & Answers

**Q1: Why use integers ($\mathbb{Z}$) instead of non-negative counts ($\mathbb{N}$)?**
> With $\mathbb{N}$ you cannot represent a deletion as a value in the same
> algebra. With $\mathbb{Z}$, inserts (`+1`), deletes (`-1`), and updates
> (`-1` + `+1`) are all just Z-sets, and operators like Filter, Project, and
> Join follow clean algebraic laws (linearity and bilinearity) over deltas.

**Q2: Why prune zero-weight entries on every operation?**
> Two reasons: **correctness** (`{(1, "a"): 0}` would not equal `{}` under dict
> equality and `len()` / `bool()` would be wrong) and **memory/performance**
> (deleted rows would accumulate forever in state dictionaries and slow down
> every subsequent scan or copy).

**Q3: Why does the SQLite test oracle use `WHERE rowid IN (... LIMIT ?)` for deletes?**
> SQLite tables use bag semantics (duplicates allowed), and a plain
> `DELETE FROM t WHERE col = ?` deletes *every* matching copy. Using `rowid`
> with `LIMIT ?` deletes the exact multiplicity specified by the Z-set weight.
