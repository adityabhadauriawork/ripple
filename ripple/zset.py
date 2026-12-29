"""Z-set implementation: finite map from Row to non-zero integer weight."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Iterator, Mapping

from ripple.types import Row


def _check_weight(weight: int) -> int:
    if isinstance(weight, bool) or not isinstance(weight, int):
        raise TypeError(
            f"ZSet weight must be an int (not bool), got {type(weight).__name__}"
        )
    return weight


class ZSet:
    """A Z-set maps rows to non-zero integer weights.

    Invariants:
    - Every stored entry has a non-zero integer weight (zeros are always pruned).
    - Instances are logically immutable; algebraic operations return new ZSets.
    """

    __slots__ = ("_data",)

    def __init__(
        self,
        entries: Mapping[Row, int] | Iterable[tuple[Row, int]] | None = None,
    ) -> None:
        data: dict[Row, int] = {}
        if entries is not None:
            if isinstance(entries, Mapping):
                for row, weight in entries.items():
                    w = _check_weight(weight)
                    if w != 0:
                        data[row] = w
            else:
                for row, weight in entries:
                    w = _check_weight(weight)
                    if w == 0:
                        continue
                    new_w = data.get(row, 0) + w
                    if new_w == 0:
                        data.pop(row, None)
                    else:
                        data[row] = new_w
        self._data: dict[Row, int] = data

    @classmethod
    def _from_normalized(cls, data: dict[Row, int]) -> ZSet:
        """Internal constructor for an already-normalized dict (no zero weights)."""
        instance = cls.__new__(cls)
        instance._data = data
        return instance

    @classmethod
    def empty(cls) -> ZSet:
        """Return an empty Z-set (additive identity)."""
        return cls._from_normalized({})

    @classmethod
    def from_rows(cls, rows: Iterable[Row], weight: int = 1) -> ZSet:
        """Build a Z-set from an iterable of rows, each contributing `weight`."""
        w = _check_weight(weight)
        if w == 0:
            return cls.empty()
        data: dict[Row, int] = {}
        for row in rows:
            new_w = data.get(row, 0) + w
            if new_w == 0:
                data.pop(row, None)
            else:
                data[row] = new_w
        return cls._from_normalized(data)

    @classmethod
    def from_batch(
        cls,
        *,
        inserts: Iterable[Row] = (),
        deletes: Iterable[Row] = (),
        updates: Iterable[tuple[Row, Row]] = (),
    ) -> ZSet:
        """Build a delta Z-set from inserts (+1), deletes (-1), and updates (-1/+1)."""
        data: dict[Row, int] = {}

        def _add(row: Row, delta: int) -> None:
            new_w = data.get(row, 0) + delta
            if new_w == 0:
                data.pop(row, None)
            else:
                data[row] = new_w

        for row in inserts:
            _add(row, 1)
        for row in deletes:
            _add(row, -1)
        for old_row, new_row in updates:
            _add(old_row, -1)
            _add(new_row, 1)

        return cls._from_normalized(data)

    def weight(self, row: Row) -> int:
        """Return the integer weight of `row` (0 if absent)."""
        return self._data.get(row, 0)

    def items(self) -> Iterable[tuple[Row, int]]:
        """Return a view of (row, weight) pairs with non-zero weights."""
        return self._data.items()

    def rows(self) -> Iterable[Row]:
        """Return a view of distinct rows with non-zero weights."""
        return self._data.keys()

    def is_non_negative(self) -> bool:
        """Return True if all weights are strictly positive (valid multiset/bag)."""
        return all(w > 0 for w in self._data.values())

    def to_multiset(self) -> Counter[Row]:
        """Convert a non-negative Z-set to a Counter multiset.

        Raises ValueError if any row has a negative weight.
        """
        for row, w in self._data.items():
            if w < 0:
                raise ValueError(
                    f"Cannot convert ZSet with negative weight to multiset: "
                    f"{row!r} has weight {w}"
                )
        return Counter(self._data)

    def scale(self, factor: int) -> ZSet:
        """Multiply every weight by an integer `factor`."""
        f = _check_weight(factor)
        if f == 0 or not self._data:
            return ZSet.empty()
        if f == 1:
            return ZSet._from_normalized(dict(self._data))
        return ZSet._from_normalized({row: w * f for row, w in self._data.items()})

    def __add__(self, other: ZSet) -> ZSet:
        if not isinstance(other, ZSet):
            return NotImplemented
        if not self._data:
            return ZSet._from_normalized(dict(other._data))
        if not other._data:
            return ZSet._from_normalized(dict(self._data))

        # Copy the larger dict and fold the smaller one into it.
        if len(self._data) >= len(other._data):
            result = dict(self._data)
            smaller = other._data
        else:
            result = dict(other._data)
            smaller = self._data

        for row, w in smaller.items():
            new_w = result.get(row, 0) + w
            if new_w == 0:
                result.pop(row, None)
            else:
                result[row] = new_w
        return ZSet._from_normalized(result)

    def __neg__(self) -> ZSet:
        return ZSet._from_normalized({row: -w for row, w in self._data.items()})

    def __sub__(self, other: ZSet) -> ZSet:
        if not isinstance(other, ZSet):
            return NotImplemented
        if not other._data:
            return ZSet._from_normalized(dict(self._data))
        result = dict(self._data)
        for row, w in other._data.items():
            new_w = result.get(row, 0) - w
            if new_w == 0:
                result.pop(row, None)
            else:
                result[row] = new_w
        return ZSet._from_normalized(result)

    def __mul__(self, factor: int) -> ZSet:
        if isinstance(factor, bool) or not isinstance(factor, int):
            return NotImplemented
        return self.scale(factor)

    def __rmul__(self, factor: int) -> ZSet:
        if isinstance(factor, bool) or not isinstance(factor, int):
            return NotImplemented
        return self.scale(factor)

    def __len__(self) -> int:
        return len(self._data)

    def __bool__(self) -> bool:
        return bool(self._data)

    def __contains__(self, row: object) -> bool:
        return row in self._data

    def __iter__(self) -> Iterator[Row]:
        return iter(self._data)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ZSet):
            return NotImplemented
        return self._data == other._data

    def __repr__(self) -> str:
        return f"ZSet({self._data!r})"
