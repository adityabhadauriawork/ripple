"""Delta accumulator (DBSP integrator I) for materializing a stream of Z-sets."""

from __future__ import annotations

from ripple.zset import ZSet


class Accumulator:
    """Integrates a stream of Z-set deltas into a running total Z-set.

    Unlike BaseTable, an Accumulator permits negative weights so it can also
    materialize derived intermediate streams.
    """

    def __init__(self) -> None:
        self._state = ZSet.empty()

    @property
    def state(self) -> ZSet:
        return self._state

    def step(self, delta: ZSet) -> ZSet:
        """Add `delta` to the accumulated state and return the updated state."""
        self._state = self._state + delta
        return self._state
