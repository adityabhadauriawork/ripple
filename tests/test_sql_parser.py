"""Milestone 2 Stages 1-2 tests: handwritten SQL lexer and parser."""

from __future__ import annotations

import pytest

from ripple.sql import (
    ColumnDef,
    ColumnRef,
    Comparison,
    CountStar,
    CreateLiveViewStmt,
    CreateTableStmt,
    JoinClause,
    LiteralExpr,
    SQLParseError,
    SelectItem,
    SelectStmt,
    SumExpr,
    TableRef,
    parse_sql,
)


def test_parse_create_table() -> None:
    stmt = parse_sql(
        "CREATE TABLE orders (id INTEGER, cust_id INT NOT NULL, region TEXT);"
    )
    assert stmt == CreateTableStmt(
        name="orders",
        columns=(
            ColumnDef("id", "INTEGER"),
            ColumnDef("cust_id", "INTEGER"),
            ColumnDef("region", "TEXT"),
        ),
    )


def test_parse_create_live_view_full_query() -> None:
    sql = """
        -- Region sales summary
        CREATE LIVE VIEW region_totals AS
        SELECT c.region, COUNT(*) AS cnt, SUM(o.cents) AS total
        FROM orders o
        INNER JOIN customers c ON o.cust_id = c.id
        WHERE o.cents >= -100 AND c.region != 'it''s'
        GROUP BY c.region;
    """
    stmt = parse_sql(sql)
    assert stmt == CreateLiveViewStmt(
        name="region_totals",
        query=SelectStmt(
            select_items=(
                SelectItem(ColumnRef("c", "region"), None),
                SelectItem(CountStar(), "cnt"),
                SelectItem(SumExpr(ColumnRef("o", "cents")), "total"),
            ),
            from_table=TableRef("orders", "o"),
            joins=(
                JoinClause(
                    table=TableRef("customers", "c"),
                    left_col=ColumnRef("o", "cust_id"),
                    right_col=ColumnRef("c", "id"),
                ),
            ),
            where=(
                Comparison(ColumnRef("o", "cents"), ">=", LiteralExpr(-100)),
                Comparison(ColumnRef("c", "region"), "!=", LiteralExpr("it's")),
            ),
            group_by=(ColumnRef("c", "region"),),
        ),
    )


def test_parse_ne_diamond_operator_normalized() -> None:
    stmt = parse_sql("SELECT x FROM t WHERE x <> 5")
    assert isinstance(stmt, SelectStmt)
    assert stmt.where == (Comparison(ColumnRef(None, "x"), "!=", LiteralExpr(5)),)


@pytest.mark.parametrize(
    "bad_sql",
    [
        "SELECT x FROM a LEFT JOIN b ON a.id = b.id",
        "SELECT x FROM a RIGHT JOIN b ON a.id = b.id",
        "SELECT x FROM a FULL OUTER JOIN b ON a.id = b.id",
        "SELECT x FROM a CROSS JOIN b",
        "SELECT x FROM t WHERE x = NULL",
        "SELECT x FROM t WHERE x IS NULL",
        "SELECT x FROM t WHERE x = 1 OR x = 2",
        "SELECT x FROM (SELECT x FROM t) sub",
        "SELECT x FROM t WHERE x IN (SELECT id FROM u)",
        "SELECT DISTINCT x FROM t",
        "SELECT * FROM t",
        "SELECT AVG(x) FROM t GROUP BY k",
        "SELECT COUNT(x) FROM t GROUP BY k",
        "SELECT x FROM t ORDER BY x",
        "SELECT x FROM t LIMIT 10",
        "SELECT k, COUNT(*) FROM t GROUP BY k HAVING COUNT(*) > 1",
        "SELECT x FROM a JOIN b ON a.id < b.id",
        "CREATE TABLE t (x FLOAT)",
        "CREATE TABLE t (x INTEGER NULL)",
        "SELECT x FROM t WHERE x = 1.5",
        "SELECT x FROM t WHERE x = 'unterminated",
        "DROP TABLE t",
    ],
)
def test_parser_rejects_unsupported_sql_clearly(bad_sql: str) -> None:
    with pytest.raises(SQLParseError):
        parse_sql(bad_sql)
