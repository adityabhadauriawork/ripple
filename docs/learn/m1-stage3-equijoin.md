# Milestone 1, Stage 3 — Inner Equi-Join Operator

## How It Works
`EquiJoin` (`ripple/operators/join.py`) maintains two hash indexes—one for the
left table ($A$) and one for the right table ($B$)—mapping each join key to the
live rows (and their weights) with that key.

When a batch arrives with changes $\Delta A$ and $\Delta B$:
1. Compute $\Delta A \bowtie B_{\text{old}}$ (new/deleted left rows matched against old right rows).
2. Compute $A_{\text{old}} \bowtie \Delta B$ (old left rows matched against new/deleted right rows).
3. Compute $\Delta A \bowtie \Delta B$ (new/deleted left rows matched against new/deleted right rows).
4. Sum the three results (pruning zeros) and **then** update $A$ and $B$'s indexes.

Worked example—deleting matching rows on both sides in the same batch:
- Old state: $A = \{(1, \text{"a"}): +1\}$, $B = \{(1, 100): +1\}$. Joined view has `(1, "a", 1, 100): +1`.
- Batch: $\Delta A = \{(1, \text{"a"}): -1\}$, $\Delta B = \{(1, 100): -1\}$.
- Term 1 ($\Delta A \bowtie B_{\text{old}}$): $(-1)(+1) = -1$
- Term 2 ($A_{\text{old}} \bowtie \Delta B$): $(+1)(-1) = -1$
- Term 3 ($\Delta A \bowtie \Delta B$): $(-1)(-1) = +1$
- Total output delta: $-1 - 1 + 1 = -1$. The joined row is retracted **once**, not twice!

## Why It Was Designed This Way
Unlike `Filter` and `Project`, a join is **bilinear**, not linear—you must know
the other table's existing rows to know what a new or deleted row matches.
Indexing both sides by join key turns each delta lookup into $O(1)$ average
hash lookup instead of scanning the full opposite table.

## Likely Interview Questions & Answers

**Q1: Why is the $\Delta A \bowtie \Delta B$ term necessary?**
> Without it, two classic bugs happen whenever a single batch touches both
> sides: (1) inserting matching rows into $A$ and $B$ in the same batch would
> emit nothing (`0` instead of `+1`), and (2) deleting matching rows from $A$
> and $B$ in the same batch would double-retract (`-2` instead of `-1`).

**Q2: What happens if you update $A$'s index before computing $A_{\text{old}} \bowtie \Delta B$?**
> If you update $A$ to $A_{\text{new}} = A_{\text{old}} + \Delta A$ first, then
> $A_{\text{new}} \bowtie \Delta B$ already includes $\Delta A \bowtie \Delta B$.
> If you also added $\Delta A \bowtie \Delta B$ separately, you would
> double-count it! Computing all three terms against the OLD states—and
> updating indexes last—matches the exact DBSP formula and avoids subtle
> ordering bugs.

**Q3: When is an incremental join slower than a full recomputation?**
> When a delta touches a hot join key with huge fanout (many-to-many join) or
> when the batch changes a large fraction of both tables—at that point,
> maintaining two hash indexes and iterating over cross-products in Python can
> be slower than a single optimized C-level hash/index join in SQLite.
