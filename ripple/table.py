"""Base table with atomic batch validation against non-negative bag invariants."""

from __future__ import annotations

from ripple.types import validate_row
from ripple.zset import ZSet


class InvalidDeltaError(ValueError):
    """Raised when a batch delta would make a base table row count negative."""


class BaseTable:
    """A base relation storing rows with strictly positive multiplicities.

    Applying a delta is atomic: the entire batch is validated first (row types,
    arity, and non-negative resulting weights). If any check fails, the table
    state is left completely unchanged.
    """

    def __init__(self, arity: int | None = None) -> None:
        if arity is not None and arity < 0:
            raise ValueError(f"Table arity must be non-negative, got {arity}")
        self._arity = arity
        self._state = ZSet.empty()

    @property
    def arity(self) -> int | None:
        return self._arity

    @property
    def state(self) -> ZSet:
        """Current table contents as a non-negative ZSet."""
        return self._state

    def apply(self, delta: ZSet) -> ZSet:
        """Atomically validate and apply `delta` to the base table.

        Returns `delta` unchanged on success so it can be forwarded directly
        into downstream incremental operators.
        """
        # Phase 1: Validate the entire batch before mutating anything.
        for row, weight in delta.items():
            validate_row(row, expected_arity=self._arity)
            resulting_weight = self._state.weight(row) + weight
            if resulting_weight < 0:
                raise InvalidDeltaError(
                    f"Cannot delete row {row!r}: current weight is "
                    f"{self._state.weight(row)}, delta is {weight}"
                )

        # Phase 2: Commit the batch atomically.
        self._state = self._state + delta
        return delta
