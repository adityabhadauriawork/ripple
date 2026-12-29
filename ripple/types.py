"""Core value and row type definitions for Ripple."""

from __future__ import annotations

type Value = int | str
type Row = tuple[Value, ...]


def is_valid_value(value: object) -> bool:
    """Return True if value is a non-null int (excluding bool) or str."""
    return (isinstance(value, int) and not isinstance(value, bool)) or isinstance(
        value, str
    )


def validate_row(row: Row, expected_arity: int | None = None) -> None:
    """Validate that a row is a tuple of valid Values with optional fixed arity."""
    if not isinstance(row, tuple):
        raise TypeError(f"Row must be a tuple, got {type(row).__name__}")
    if expected_arity is not None and len(row) != expected_arity:
        raise ValueError(
            f"Expected row of arity {expected_arity}, got {len(row)}: {row!r}"
        )
    for idx, val in enumerate(row):
        if not is_valid_value(val):
            raise TypeError(
                f"Invalid value at column {idx}: {val!r} ({type(val).__name__}). "
                "Only non-null int and str are supported."
            )
