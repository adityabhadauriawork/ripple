"""Base table with atomic O(|delta|) batch validation and update."""

from __future__ import annotations

from ripple.types import Row, validate_row
from ripple.zset import ZSet


class InvalidDeltaError(ValueError):
    """Raised when a batch delta would make a base table row count negative."""


class BaseTable:
    """A base relation storing rows with strictly positive multiplicities.

    Applying a delta is atomic and O(|delta|): the entire batch is validated
    first (row types, arity, and non-negative resulting weights), then folded
    into the table's internal dict in place without copying the full table.
    """

    def __init__(self, arity: int | None = None) -> None:
        if arity is not None and arity < 0:
            raise ValueError(f"Table arity must be non-negative, got {arity}")
        self._arity = arity
        self._data: dict[Row, int] = {}

    @property
    def arity(self) -> int | None:
        return self._arity

    @property
    def state(self) -> ZSet:
        """Return an immutable ZSet snapshot of the current table contents."""
        return ZSet._from_normalized(dict(self._data))

    def weight(self, row: Row) -> int:
        """O(1) lookup of a row's current multiplicity."""
        return self._data.get(row, 0)

    def __len__(self) -> int:
        return len(self._data)

    def apply(self, delta: ZSet) -> ZSet:
        """Atomically validate and apply `delta` to the base table in O(|delta|).

        Returns `delta` unchanged on success so it can be forwarded directly
        into downstream incremental operators.
        """
        data = self._data
        # Phase 1: Validate the entire batch before mutating anything.
        for row, weight in delta.items():
            validate_row(row, expected_arity=self._arity)
            resulting_weight = data.get(row, 0) + weight
            if resulting_weight < 0:
                raise InvalidDeltaError(
                    f"Cannot delete row {row!r}: current weight is "
                    f"{data.get(row, 0)}, delta is {weight}"
                )

        # Phase 2: Commit the batch atomically in O(|delta|).
        for row, weight in delta.items():
            new_w = data.get(row, 0) + weight
            if new_w == 0:
                data.pop(row, None)
            else:
                data[row] = new_w
        return delta
