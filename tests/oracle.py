"""SQLite reference oracle for verifying Ripple incremental results as multisets."""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from ripple.types import Row, Value
from ripple.zset import ZSet


@dataclass(frozen=True)
class TableSpec:
    """Schema specification for a SQLite reference table."""

    name: str
    columns: tuple[tuple[str, str], ...]  # (col_name, "INTEGER" | "TEXT")


class SQLiteOracle:
    """In-memory SQLite database used as the ground-truth multiset oracle."""

    def __init__(self, tables: Sequence[TableSpec]) -> None:
        self._conn = sqlite3.connect(":memory:")
        self._specs: dict[str, TableSpec] = {}
        with self._conn:
            for spec in tables:
                self._specs[spec.name] = spec
                cols_sql = ", ".join(
                    f'"{col_name}" {col_type} NOT NULL'
                    for col_name, col_type in spec.columns
                )
                self._conn.execute(f'CREATE TABLE "{spec.name}" ({cols_sql})')

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> SQLiteOracle:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def apply_delta(self, table_name: str, delta: ZSet) -> None:
        """Apply a ZSet delta to a SQLite table preserving exact bag multiplicities."""
        spec = self._specs[table_name]
        col_names = [col for col, _ in spec.columns]
        placeholders = ", ".join("?" for _ in col_names)
        insert_sql = f'INSERT INTO "{table_name}" VALUES ({placeholders})'
        where_clause = " AND ".join(f'"{col}" = ?' for col in col_names)
        delete_sql = (
            f'DELETE FROM "{table_name}" '
            f'WHERE rowid IN (SELECT rowid FROM "{table_name}" '
            f"WHERE {where_clause} LIMIT ?)"
        )

        with self._conn:
            cur = self._conn.cursor()
            # Apply inserts first, then deletes, or either order since ZSet
            # already cancelled any same-row +w/-w pairs.
            for row, weight in delta.items():
                if weight > 0:
                    cur.executemany(insert_sql, [row] * weight)
                elif weight < 0:
                    to_delete = -weight
                    cur.execute(delete_sql, (*row, to_delete))
                    if cur.rowcount != to_delete:
                        raise AssertionError(
                            f"SQLite oracle delete mismatch on {table_name} for {row!r}: "
                            f"requested {to_delete}, deleted {cur.rowcount}"
                        )

    def query_multiset(
        self, sql: str, params: Sequence[Value] = ()
    ) -> Counter[Row]:
        """Run a full SQL query and return the result rows as a Counter multiset."""
        cur = self._conn.execute(sql, params)
        return Counter(tuple(row) for row in cur.fetchall())

    def assert_matches(
        self, actual: ZSet, sql: str, params: Sequence[Value] = ()
    ) -> None:
        """Assert that `actual` is non-negative and equals SQLite's full query result."""
        actual_ms = actual.to_multiset()
        expected_ms = self.query_multiset(sql, params)
        assert actual_ms == expected_ms, (
            f"Multiset mismatch against SQLite!\n"
            f"  Extra in Ripple:   {actual_ms - expected_ms}\n"
            f"  Missing in Ripple: {expected_ms - actual_ms}"
        )
