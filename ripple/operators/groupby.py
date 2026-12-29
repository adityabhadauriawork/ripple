"""Incremental GroupBy operator supporting COUNT(*) and multiple SUM(col) aggregates."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ripple.types import Row
from ripple.zset import ZSet


@dataclass(frozen=True)
class Count:
    """Aggregate specification for COUNT(*)."""


@dataclass(frozen=True)
class Sum:
    """Aggregate specification for SUM(column_index)."""

    column: int

    def __post_init__(self) -> None:
        if isinstance(self.column, bool) or not isinstance(self.column, int):
            raise TypeError(f"Sum column must be an int, got {type(self.column).__name__}")
        if self.column < 0:
            raise ValueError(f"Sum column index must be non-negative, got {self.column}")


type Aggregate = Count | Sum


class GroupBy:
    """Stateful incremental GROUP BY with COUNT(*) and one or more SUM(col)s.

    Maintains per-group `(row_count, sum_0, sum_1, ...)`. On each `step(delta)`:
    1. Applies the ENTIRE batch to each affected group's state first.
    2. Deletes a group when its `row_count` reaches 0.
    3. Retracts the old output row (-1) and emits the new output row (+1) once.
       If the output row is unchanged, emits nothing for that group.

    Output row layout: `(*group_key_values, *aggregate_values)` in the order
    specified by `key_cols` and `aggregates`.
    """

    def __init__(
        self,
        key_cols: int | Sequence[int],
        aggregates: Sequence[Aggregate],
    ) -> None:
        if isinstance(key_cols, int):
            cols = (key_cols,)
        else:
            cols = tuple(key_cols)

        if not cols:
            raise ValueError("GroupBy requires at least one key column")
        if any(isinstance(c, bool) or not isinstance(c, int) or c < 0 for c in cols):
            raise ValueError(f"GroupBy key columns must be non-negative ints, got {cols}")
        if not aggregates:
            raise ValueError("GroupBy requires at least one aggregate")

        self._key_cols: tuple[int, ...] = cols
        self._aggregates: tuple[Aggregate, ...] = tuple(aggregates)

        # Map each Sum aggregate to its slot in per-group state (slot 0 is always row_count).
        self._sum_cols: list[int] = []
        self._output_slots: list[int] = []
        for agg in self._aggregates:
            if isinstance(agg, Count):
                self._output_slots.append(0)
            elif isinstance(agg, Sum):
                slot = 1 + len(self._sum_cols)
                self._sum_cols.append(agg.column)
                self._output_slots.append(slot)
            else:
                raise TypeError(f"Unsupported aggregate: {agg!r}")

        self._state_width: int = 1 + len(self._sum_cols)
        self._groups: dict[Row, list[int]] = {}

    @property
    def group_count(self) -> int:
        """Number of currently active (non-empty) groups."""
        return len(self._groups)

    def _format_row(self, gkey: Row, state: list[int]) -> Row:
        return gkey + tuple(state[slot] for slot in self._output_slots)

    def step(self, delta: ZSet) -> ZSet:
        """Apply `delta` batch-first per group and emit minimal retractions/emissions."""
        if not delta:
            return ZSet.empty()

        key_cols = self._key_cols
        sum_cols = self._sum_cols
        state_width = self._state_width
        single_key = len(key_cols) == 1
        k0 = key_cols[0]

        # Phase 1: Fold the entire batch into per-group deltas.
        batch_deltas: dict[Row, list[int]] = {}
        if single_key and len(sum_cols) == 1:
            s0 = sum_cols[0]
            for row, weight in delta.items():
                gkey: Row = (row[k0],)
                d = batch_deltas.get(gkey)
                if d is None:
                    d = [0, 0]
                    batch_deltas[gkey] = d
                d[0] += weight
                val = row[s0]
                if type(val) is not int:
                    raise TypeError(
                        f"SUM column {s0} requires int, got {val!r} ({type(val).__name__})"
                    )
                d[1] += weight * val
        else:
            for row, weight in delta.items():
                gkey = (row[k0],) if single_key else tuple(row[c] for c in key_cols)
                d = batch_deltas.get(gkey)
                if d is None:
                    d = [0] * state_width
                    batch_deltas[gkey] = d
                d[0] += weight
                for i, col in enumerate(sum_cols):
                    val = row[col]
                    if type(val) is not int:
                        raise TypeError(
                            f"SUM column {col} requires int, got {val!r} ({type(val).__name__})"
                        )
                    d[1 + i] += weight * val

        # Phase 2: Update each affected group once and emit at most (-1 old, +1 new).
        out: dict[Row, int] = {}
        for gkey, d in batch_deltas.items():
            old_state = self._groups.get(gkey)
            old_row = (
                self._format_row(gkey, old_state) if old_state is not None else None
            )

            if old_state is None:
                new_state = d
            else:
                new_state = [old_state[j] + d[j] for j in range(state_width)]

            if new_state[0] == 0:
                self._groups.pop(gkey, None)
                new_row: Row | None = None
            else:
                self._groups[gkey] = new_state
                new_row = self._format_row(gkey, new_state)

            if old_row == new_row:
                continue

            if old_row is not None:
                w = out.get(old_row, 0) - 1
                if w == 0:
                    out.pop(old_row, None)
                else:
                    out[old_row] = w
            if new_row is not None:
                w = out.get(new_row, 0) + 1
                if w == 0:
                    out.pop(new_row, None)
                else:
                    out[new_row] = w

        return ZSet._from_normalized(out)
