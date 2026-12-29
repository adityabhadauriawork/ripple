"""Milestone 2 Stage 3 tests: SQL planner, Database engine, and semantic error checks."""

from __future__ import annotations

import pytest

from ripple import Database, InvalidDeltaError, ZSet
from ripple.sql import SQLPlanError


def test_database_create_table_view_and_incremental_updates() -> None:
    db = Database()
    db.execute_ddl("CREATE TABLE customers (id INTEGER, region TEXT)")
    db.execute_ddl("CREATE TABLE orders (id INTEGER, cust_id INTEGER, cents INTEGER)")

    # Insert initial data BEFORE creating the live view to verify catch-up.
    db.apply(
        {
            "customers": ZSet({(1, "east"): 1, (2, "west"): 1}),
            "orders": ZSet({(10, 1, 500): 1, (11, 2, 100): 1}),
        }
    )

    db.execute_ddl(
        """
        CREATE LIVE VIEW region_summary AS
        SELECT SUM(o.cents) AS total_cents, c.region, COUNT(*) AS order_cnt
        FROM orders o
        INNER JOIN customers c ON c.id = o.cust_id
        WHERE o.cents >= 200
        GROUP BY c.region
        """
    )

    assert db.view_columns("region_summary") == ("total_cents", "region", "order_cnt")
    assert db.view_state("region_summary") == ZSet({(500, "east", 1): 1})

    # Apply incremental batch touching both tables.
    deltas = db.apply(
        {
            "orders": ZSet({(12, 1, 300): 1, (13, 2, 400): 1}),
        }
    )
    assert deltas == {
        "region_summary": ZSet(
            {(500, "east", 1): -1, (800, "east", 2): 1, (400, "west", 1): 1}
        )
    }
    assert db.view_state("region_summary") == ZSet(
        {(800, "east", 2): 1, (400, "west", 1): 1}
    )

    graph = db.view_graph("region_summary")
    assert graph["view"] == "region_summary"
    assert len(graph["nodes"]) == 6  # type: ignore[arg-type]


def test_database_view_graph_structure() -> None:
    db = Database()
    db.execute_ddl("CREATE TABLE customers (id INTEGER, region TEXT)")
    db.execute_ddl("CREATE TABLE orders (id INTEGER, cust_id INTEGER, cents INTEGER)")
    db.execute_ddl(
        """
        CREATE LIVE VIEW v AS
        SELECT c.region, COUNT(*) AS cnt
        FROM orders o
        INNER JOIN customers c ON o.cust_id = c.id
        WHERE o.cents > 0
        GROUP BY c.region
        """
    )
    graph = db.view_graph("v")
    kinds = [n["kind"] for n in graph["nodes"]]  # type: ignore[index]
    assert kinds == ["TableScan", "TableScan", "EquiJoin", "Filter", "GroupBy", "Project"]


def test_database_multi_table_apply_is_atomic() -> None:
    db = Database()
    db.execute_ddl("CREATE TABLE a (id INTEGER)")
    db.execute_ddl("CREATE TABLE b (id INTEGER)")
    db.apply({"a": ZSet({(1,): 1})})

    # Valid insert on 'a', invalid delete of missing row on 'b'.
    with pytest.raises(InvalidDeltaError):
        db.apply({"a": ZSet({(2,): 1}), "b": ZSet({(99,): -1})})

    # 'a' must remain completely untouched.
    assert db.table_state("a") == ZSet({(1,): 1})
    assert db.table_state("b") == ZSet.empty()


def test_database_self_join_with_aliases() -> None:
    db = Database()
    db.execute_ddl("CREATE TABLE edges (src INTEGER, dst INTEGER)")
    db.execute_ddl(
        """
        CREATE LIVE VIEW two_hop AS
        SELECT e1.src, e2.dst
        FROM edges e1
        INNER JOIN edges e2 ON e1.dst = e2.src
        """
    )
    db.apply({"edges": ZSet({(1, 2): 1, (2, 3): 1})})
    assert db.view_state("two_hop") == ZSet({(1, 3): 1})


@pytest.mark.parametrize(
    "bad_view_sql",
    [
        # Unknown table
        "CREATE LIVE VIEW v AS SELECT x FROM nope",
        # Unknown column
        "CREATE LIVE VIEW v AS SELECT nope FROM orders",
        # Ambiguous unqualified column across join
        "CREATE LIVE VIEW v AS SELECT id FROM orders INNER JOIN customers ON orders.cust_id = customers.id",
        # Type mismatch in WHERE
        "CREATE LIVE VIEW v AS SELECT id FROM orders WHERE cents = 'abc'",
        # Type mismatch in JOIN ON
        "CREATE LIVE VIEW v AS SELECT o.id FROM orders o INNER JOIN customers c ON o.cents = c.region",
        # SUM on TEXT column
        "CREATE LIVE VIEW v AS SELECT id, SUM(region) FROM customers GROUP BY id",
        # Aggregate without GROUP BY
        "CREATE LIVE VIEW v AS SELECT COUNT(*) FROM orders",
        # GROUP BY without aggregate
        "CREATE LIVE VIEW v AS SELECT region FROM customers GROUP BY region",
        # Non-grouped column in SELECT
        "CREATE LIVE VIEW v AS SELECT id, region, COUNT(*) FROM customers GROUP BY region",
        # Self-join without distinct aliases
        "CREATE LIVE VIEW v AS SELECT id FROM orders INNER JOIN orders ON orders.id = orders.id",
    ],
)
def test_planner_rejects_invalid_semantics(bad_view_sql: str) -> None:
    db = Database()
    db.execute_ddl("CREATE TABLE customers (id INTEGER, region TEXT)")
    db.execute_ddl("CREATE TABLE orders (id INTEGER, cust_id INTEGER, cents INTEGER)")
    with pytest.raises(SQLPlanError):
        db.execute_ddl(bad_view_sql)
