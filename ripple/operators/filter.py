"""Incremental Filter operator (stateless linear operator)."""

from __future__ import annotations

from collections.abc import Callable

from ripple.types import Row
from ripple.zset import ZSet


class Filter:
    """Filters a Z-set delta stream by a pure row predicate.

    Because selection is linear over Z-sets:
        Filter(A + dA) - Filter(A) = Filter(dA)
    the operator needs no internal state and processes only the incoming delta.
    """

    def __init__(self, predicate: Callable[[Row], bool]) -> None:
        self._predicate = predicate

    def step(self, delta: ZSet) -> ZSet:
        """Return the subset of `delta` whose rows satisfy the predicate."""
        pred = self._predicate
        out = {row: weight for row, weight in delta.items() if pred(row)}
        return ZSet._from_normalized(out)
