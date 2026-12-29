"""Incremental Project operator (stateless linear operator with weight coalescing)."""

from __future__ import annotations

from collections.abc import Callable

from ripple.types import Row
from ripple.zset import ZSet


class Project:
    """Projects each row in a Z-set delta via a pure row-to-row mapper.

    Because bag projection is linear over Z-sets:
        Project(A + dA) - Project(A) = Project(dA)
    it needs no internal state. When distinct input rows map to the same output
    row, their weights are summed (and pruned if the sum reaches 0).
    """

    def __init__(self, mapper: Callable[[Row], Row]) -> None:
        self._mapper = mapper

    @classmethod
    def columns(cls, *indices: int) -> Project:
        """Convenience constructor projecting specific column indices in order."""
        if not indices:
            raise ValueError("Project.columns requires at least one column index")
        if any(i < 0 for i in indices):
            raise ValueError(f"Column indices must be non-negative, got {indices}")
        cols = tuple(indices)
        return cls(lambda row: tuple(row[i] for i in cols))

    def step(self, delta: ZSet) -> ZSet:
        """Project each row in `delta`, summing colliding weights and pruning zeros."""
        mapper = self._mapper
        out: dict[Row, int] = {}
        for row, weight in delta.items():
            projected = mapper(row)
            new_w = out.get(projected, 0) + weight
            if new_w == 0:
                out.pop(projected, None)
            else:
                out[projected] = new_w
        return ZSet._from_normalized(out)
