"""Shared Hypothesis strategies for Ripple property tests."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from hypothesis import settings
from hypothesis import strategies as st

from ripple.types import Row, Value
from ripple.zset import ZSet

# Disable per-example wall-clock deadlines (default 200ms) to avoid flaky
# DeadlineExceeded failures from OS/OneDrive scheduling stalls; example count
# and all test assertions remain unchanged.
settings.register_profile("ripple", deadline=None)
settings.load_profile("ripple")

# Small value domains encourage duplicate rows, join key collisions,
# and group-by collisions in property tests.
SMALL_INTS = st.integers(min_value=-5, max_value=5)
SMALL_STRS = st.sampled_from(["a", "b", "c", "d"])


def value_strategy(col_type: str) -> st.SearchStrategy[Value]:
    if col_type == "INTEGER":
        return SMALL_INTS
    if col_type == "TEXT":
        return SMALL_STRS
    raise ValueError(f"Unsupported column type: {col_type}")


def row_strategy(col_types: Sequence[str]) -> st.SearchStrategy[Row]:
    return st.tuples(*(value_strategy(t) for t in col_types))


def zset_strategy(
    col_types: Sequence[str],
    *,
    min_weight: int = -4,
    max_weight: int = 4,
    max_size: int = 12,
) -> st.SearchStrategy[ZSet]:
    """Generate arbitrary Z-sets (including negative weights and zero-weight inputs)."""
    return st.lists(
        st.tuples(row_strategy(col_types), st.integers(min_weight, max_weight)),
        max_size=max_size,
    ).map(ZSet)


@st.composite
def valid_batch_sequence(
    draw: st.DrawFn,
    col_types: Sequence[str],
    *,
    min_batches: int = 1,
    max_batches: int = 8,
    max_ops_per_batch: int = 10,
) -> list[ZSet]:
    """Generate a sequence of valid base-table delta batches.

    Explicitly exercises:
    - fresh and duplicate inserts,
    - deletes of existing rows (respecting current multiplicity),
    - updates (delete old + insert new),
    - same-batch insert+delete cancellations.
    """
    rows_st = row_strategy(col_types)
    num_batches = draw(st.integers(min_value=min_batches, max_value=max_batches))
    live: Counter[Row] = Counter()
    batches: list[ZSet] = []

    for _ in range(num_batches):
        num_ops = draw(st.integers(min_value=0, max_value=max_ops_per_batch))
        inserts: list[Row] = []
        deletes: list[Row] = []
        updates: list[tuple[Row, Row]] = []
        # Track tentative multiplicity within this batch so deletes stay valid.
        tentative = Counter(live)

        for _ in range(num_ops):
            existing = [r for r, c in tentative.items() if c > 0]
            if existing:
                op = draw(
                    st.sampled_from(
                        ["insert", "insert_dup", "delete", "update", "cancel"]
                    )
                )
            else:
                op = draw(st.sampled_from(["insert", "cancel"]))

            if op == "insert":
                row = draw(rows_st)
                inserts.append(row)
                tentative[row] += 1
            elif op == "insert_dup":
                row = draw(st.sampled_from(existing))
                inserts.append(row)
                tentative[row] += 1
            elif op == "delete":
                row = draw(st.sampled_from(existing))
                deletes.append(row)
                tentative[row] -= 1
                if tentative[row] == 0:
                    del tentative[row]
            elif op == "update":
                old_row = draw(st.sampled_from(existing))
                new_row = draw(rows_st)
                updates.append((old_row, new_row))
                tentative[old_row] -= 1
                if tentative[old_row] == 0:
                    del tentative[old_row]
                tentative[new_row] += 1
            elif op == "cancel":
                # Insert and delete the same row in one batch (net delta 0).
                row = draw(rows_st)
                inserts.append(row)
                deletes.append(row)

        delta = ZSet.from_batch(inserts=inserts, deletes=deletes, updates=updates)
        live = tentative
        batches.append(delta)

    return batches
