"""Delta accumulator (DBSP integrator I) for materializing a stream of Z-sets in O(|delta|)."""

from __future__ import annotations

from ripple.types import Row
from ripple.zset import ZSet


class Accumulator:
    """Integrates a stream of Z-set deltas into a running total Z-set in O(|delta|).

    Unlike BaseTable, an Accumulator permits negative weights so it can also
    materialize derived intermediate streams.
    """

    def __init__(self) -> None:
        self._data: dict[Row, int] = {}

    @property
    def state(self) -> ZSet:
        """Return an immutable ZSet snapshot of the accumulated state."""
        return ZSet._from_normalized(dict(self._data))

    def __len__(self) -> int:
        return len(self._data)

    def add(self, delta: ZSet) -> None:
        """Fold `delta` into the accumulated state in O(|delta|) without copying."""
        data = self._data
        for row, w in delta.items():
            new_w = data.get(row, 0) + w
            if new_w == 0:
                data.pop(row, None)
            else:
                data[row] = new_w

    def step(self, delta: ZSet) -> ZSet:
        """Fold `delta` into the accumulated state and return a snapshot."""
        self.add(delta)
        return self.state
