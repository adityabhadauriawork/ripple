"""SQL front-end error types."""

from __future__ import annotations


class SQLError(ValueError):
    """Base error for Ripple's SQL front end."""


class SQLParseError(SQLError):
    """Raised on syntax errors or unsupported SQL grammar constructs."""

    def __init__(self, message: str, position: int | None = None) -> None:
        self.position = position
        full = f"{message} (at char {position})" if position is not None else message
        super().__init__(full)


class SQLPlanError(SQLError):
    """Raised on semantic or type errors when planning a SQL statement."""
