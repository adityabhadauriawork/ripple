"""Operator protocol definitions for Ripple's incremental delta engine."""

from __future__ import annotations

from typing import Protocol

from ripple.zset import ZSet


class UnaryOperator(Protocol):
    """An incremental operator taking a single input delta stream."""

    def step(self, delta: ZSet) -> ZSet: ...


class BinaryOperator(Protocol):
    """An incremental operator taking two input delta streams."""

    def step(self, left_delta: ZSet, right_delta: ZSet) -> ZSet: ...
