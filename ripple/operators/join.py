"""Incremental Inner Equi-Join operator (stateful bilinear operator)."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Sequence

from ripple.types import Row
from ripple.zset import ZSet


def _make_key_fn(cols: int | Sequence[int]) -> Callable[[Row], Hashable]:
    if isinstance(cols, int):
        if cols < 0:
            raise ValueError(f"Join column index must be non-negative, got {cols}")
        idx = cols
        return lambda row: row[idx]
    col_tuple = tuple(cols)
    if not col_tuple:
        raise ValueError("EquiJoin requires at least one join column")
    if any(c < 0 for c in col_tuple):
        raise ValueError(f"Join column indices must be non-negative, got {col_tuple}")
    if len(col_tuple) == 1:
        idx = col_tuple[0]
        return lambda row: row[idx]
    return lambda row: tuple(row[c] for c in col_tuple)


class EquiJoin:
    """Stateful incremental inner equi-join over two Z-set streams.

    Because inner join is bilinear over Z-sets:
        (A + dA) ⋈ (B + dB) - (A ⋈ B) = (dA ⋈ B_old) + (A_old ⋈ dB) + (dA ⋈ dB)
    Both sides are kept indexed by join key. Each `step(left_delta, right_delta)`
    computes all three terms using the OLD states of A and B, then updates both
    indexes (pruning zero-weight rows and empty key buckets).
    """

    def __init__(
        self,
        left_key: Callable[[Row], Hashable],
        right_key: Callable[[Row], Hashable],
        combine: Callable[[Row, Row], Row] | None = None,
    ) -> None:
        self._left_key = left_key
        self._right_key = right_key
        self._combine: Callable[[Row, Row], Row] = (
            combine if combine is not None else (lambda left, right: left + right)
        )
        self._left_index: dict[Hashable, dict[Row, int]] = {}
        self._right_index: dict[Hashable, dict[Row, int]] = {}

    @classmethod
    def on_columns(
        cls,
        left_cols: int | Sequence[int],
        right_cols: int | Sequence[int],
        combine: Callable[[Row, Row], Row] | None = None,
    ) -> EquiJoin:
        """Convenience constructor joining on one or more column indices."""
        return cls(
            left_key=_make_key_fn(left_cols),
            right_key=_make_key_fn(right_cols),
            combine=combine,
        )

    @property
    def left_key_count(self) -> int:
        """Number of active join keys currently indexed on the left side."""
        return len(self._left_index)

    @property
    def right_key_count(self) -> int:
        """Number of active join keys currently indexed on the right side."""
        return len(self._right_index)

    def step(self, left_delta: ZSet, right_delta: ZSet) -> ZSet:
        """Compute the join output delta and update both indexed states."""
        if not left_delta and not right_delta:
            return ZSet.empty()

        left_key_fn = self._left_key
        right_key_fn = self._right_key
        combine = self._combine

        # Group incoming deltas by join key.
        da_by_key: dict[Hashable, list[tuple[Row, int]]] = {}
        for row, w in left_delta.items():
            k = left_key_fn(row)
            bucket = da_by_key.get(k)
            if bucket is None:
                da_by_key[k] = [(row, w)]
            else:
                bucket.append((row, w))

        db_by_key: dict[Hashable, list[tuple[Row, int]]] = {}
        for row, w in right_delta.items():
            k = right_key_fn(row)
            bucket = db_by_key.get(k)
            if bucket is None:
                db_by_key[k] = [(row, w)]
            else:
                bucket.append((row, w))

        out: dict[Row, int] = {}

        def _emit(left_row: Row, right_row: Row, weight: int) -> None:
            joined = combine(left_row, right_row)
            new_w = out.get(joined, 0) + weight
            if new_w == 0:
                out.pop(joined, None)
            else:
                out[joined] = new_w

        # Term 1: dA ⋈ B_old
        for k, left_entries in da_by_key.items():
            right_old = self._right_index.get(k)
            if right_old is None:
                continue
            for lr, lw in left_entries:
                for rr, rw in right_old.items():
                    _emit(lr, rr, lw * rw)

        # Term 2: A_old ⋈ dB
        for k, right_entries in db_by_key.items():
            left_old = self._left_index.get(k)
            if left_old is None:
                continue
            for lr, lw in left_old.items():
                for rr, rw in right_entries:
                    _emit(lr, rr, lw * rw)

        # Term 3: dA ⋈ dB
        if da_by_key and db_by_key:
            for k, left_entries in da_by_key.items():
                right_entries = db_by_key.get(k)
                if right_entries is None:
                    continue
                for lr, lw in left_entries:
                    for rr, rw in right_entries:
                        _emit(lr, rr, lw * rw)

        # Update indexed states AFTER computing all three terms against OLD states.
        _apply_to_index(self._left_index, da_by_key)
        _apply_to_index(self._right_index, db_by_key)

        return ZSet._from_normalized(out)


def _apply_to_index(
    index: dict[Hashable, dict[Row, int]],
    delta_by_key: dict[Hashable, list[tuple[Row, int]]],
) -> None:
    """Fold keyed delta entries into an index, pruning zero weights and empty keys."""
    for k, entries in delta_by_key.items():
        bucket = index.get(k)
        if bucket is None:
            bucket = {}
            index[k] = bucket
        for row, w in entries:
            new_w = bucket.get(row, 0) + w
            if new_w == 0:
                bucket.pop(row, None)
            else:
                bucket[row] = new_w
        if not bucket:
            del index[k]
