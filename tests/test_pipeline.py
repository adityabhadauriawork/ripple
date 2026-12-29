"""Stage 5 tests: composed multi-operator pipelines verified against SQLite."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from ripple import Accumulator, BaseTable, Count, EquiJoin, Filter, GroupBy, Project, Sum, ZSet
from tests.conftest import SMALL_INTS, valid_batch_sequence
from tests.oracle import SQLiteOracle, TableSpec

ORDERS_SCHEMA = ("INTEGER", "INTEGER", "INTEGER")  # (order_id, cust_id, cents)
CUSTOMERS_SCHEMA = ("INTEGER", "TEXT")  # (cust_id, region)


@st.composite
def order_customer_batches(
    draw: st.DrawFn,
) -> list[tuple[ZSet, ZSet]]:
    n = draw(st.integers(min_value=1, max_value=8))
    order_batches = draw(
        valid_batch_sequence(ORDERS_SCHEMA, min_batches=n, max_batches=n)
    )
    cust_batches = draw(
        valid_batch_sequence(CUSTOMERS_SCHEMA, min_batches=n, max_batches=n)
    )
    return list(zip(order_batches, cust_batches, strict=True))


@given(
    pairs=order_customer_batches(),
    min_order_cents=SMALL_INTS,
    min_region_total=SMALL_INTS,
)
def test_full_pipeline_filter_join_groupby_having_project_matches_sqlite(
    pairs: list[tuple[ZSet, ZSet]],
    min_order_cents: int,
    min_region_total: int,
) -> None:
    """End-to-end pipeline exercising all 4 operators + post-GroupBy Filter."""
    specs = [
        TableSpec(
            "orders",
            (("order_id", "INTEGER"), ("cust_id", "INTEGER"), ("cents", "INTEGER")),
        ),
        TableSpec("customers", (("id", "INTEGER"), ("region", "TEXT"))),
    ]

    orders_tbl = BaseTable(arity=3)
    customers_tbl = BaseTable(arity=2)

    # Pipeline:
    # 1. Filter orders where cents > min_order_cents
    # 2. EquiJoin orders.cust_id == customers.id -> (order_id, cust_id, cents, id, region)
    # 3. GroupBy region (col 4): COUNT(*), SUM(cents col 2) -> (region, cnt, total_cents)
    # 4. Filter (HAVING) total_cents >= min_region_total
    # 5. Project (region, total_cents, cnt)
    pre_filter = Filter(lambda r: int(r[2]) > min_order_cents)
    join = EquiJoin.on_columns(1, 0)
    groupby = GroupBy(key_cols=4, aggregates=(Count(), Sum(2)))
    having = Filter(lambda r: int(r[2]) >= min_region_total)
    project = Project.columns(0, 2, 1)
    acc = Accumulator()

    sql = """
        SELECT region, total_cents, cnt FROM (
            SELECT c.region AS region, COUNT(*) AS cnt, SUM(o.cents) AS total_cents
            FROM orders o
            INNER JOIN customers c ON o.cust_id = c.id
            WHERE o.cents > ?
            GROUP BY c.region
        )
        WHERE total_cents >= ?
    """

    with SQLiteOracle(specs) as oracle:
        for d_orders, d_customers in pairs:
            applied_o = orders_tbl.apply(d_orders)
            applied_c = customers_tbl.apply(d_customers)

            filtered_o = pre_filter.step(applied_o)
            joined = join.step(filtered_o, applied_c)
            grouped = groupby.step(joined)
            filtered_groups = having.step(grouped)
            projected = project.step(filtered_groups)
            acc.step(projected)

            oracle.apply_delta("orders", applied_o)
            oracle.apply_delta("customers", applied_c)
            oracle.assert_matches(acc.state, sql, (min_order_cents, min_region_total))


@given(batches=valid_batch_sequence(ORDERS_SCHEMA), min_cents=SMALL_INTS)
def test_single_table_filter_project_groupby_matches_sqlite(
    batches: list[ZSet], min_cents: int
) -> None:
    spec = TableSpec(
        "orders",
        (("order_id", "INTEGER"), ("cust_id", "INTEGER"), ("cents", "INTEGER")),
    )
    tbl = BaseTable(arity=3)
    flt = Filter(lambda r: int(r[2]) >= min_cents)
    proj = Project.columns(1, 2)  # (cust_id, cents)
    gb = GroupBy(key_cols=0, aggregates=(Count(), Sum(1)))
    acc = Accumulator()

    sql = """
        SELECT cust_id, COUNT(*), SUM(cents)
        FROM orders
        WHERE cents >= ?
        GROUP BY cust_id
    """

    with SQLiteOracle([spec]) as oracle:
        for batch in batches:
            applied = tbl.apply(batch)
            acc.step(gb.step(proj.step(flt.step(applied))))
            oracle.apply_delta("orders", applied)
            oracle.assert_matches(acc.state, sql, (min_cents,))
