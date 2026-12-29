"""Stage 4 tests: GroupBy unit, batch-first retraction, empty groups, and SQLite oracle."""

from __future__ import annotations

import pytest
from hypothesis import given

from ripple import Accumulator, BaseTable, Count, GroupBy, Sum, ZSet
from tests.conftest import valid_batch_sequence
from tests.oracle import SQLiteOracle, TableSpec

SCHEMA = ("TEXT", "INTEGER", "INTEGER")
COMP_SCHEMA = ("TEXT", "INTEGER", "INTEGER", "INTEGER")


def test_groupby_applies_whole_batch_and_emits_once() -> None:
    gb = GroupBy(key_cols=0, aggregates=(Count(), Sum(1)))
    acc = Accumulator()

    # Batch inserts 3 rows into group "a" at once -> single emission ("a", 3, 60): +1.
    d1 = gb.step(ZSet({("a", 10, 1): 1, ("a", 20, 2): 1, ("a", 30, 3): 1}))
    assert d1 == ZSet({("a", 3, 60): 1})
    acc.step(d1)

    # Batch deletes 10 and inserts 40 -> single retraction + single emission.
    d2 = gb.step(ZSet({("a", 10, 1): -1, ("a", 40, 4): 1}))
    assert d2 == ZSet({("a", 3, 60): -1, ("a", 3, 90): 1})
    acc.step(d2)
    assert acc.state == ZSet({("a", 3, 90): 1})


def test_groupby_emits_nothing_when_output_row_is_unchanged() -> None:
    # Only SUM(1) requested (no COUNT).
    gb = GroupBy(key_cols=0, aggregates=(Sum(1),))
    acc = Accumulator()

    acc.step(gb.step(ZSet({("a", 10, 1): 1})))
    assert acc.state == ZSet({("a", 10): 1})

    # Insert ("a", 0, 2): row_count becomes 2, but SUM(1) stays 10 -> emit nothing!
    d2 = gb.step(ZSet({("a", 0, 2): 1}))
    assert d2 == ZSet.empty()
    assert gb.group_count == 1

    # Delete ("a", 0, 2): row_count returns to 1, SUM(1) still 10 -> emit nothing!
    d3 = gb.step(ZSet({("a", 0, 2): -1}))
    assert d3 == ZSet.empty()
    assert gb.group_count == 1

    # Delete ("a", 10, 1): row_count reaches 0 -> group deleted, ("a", 10) retracted!
    d4 = gb.step(ZSet({("a", 10, 1): -1}))
    assert d4 == ZSet({("a", 10): -1})
    assert gb.group_count == 0
    acc.step(d4)
    assert acc.state == ZSet.empty()


def test_groupby_zero_sum_with_positive_count_keeps_group_alive() -> None:
    gb = GroupBy(key_cols=0, aggregates=(Count(), Sum(1)))
    acc = Accumulator()

    # Rows with +5 and -5 sum to 0, but count is 2 -> group MUST stay alive.
    d1 = gb.step(ZSet({("a", 5, 0): 1, ("a", -5, 0): 1}))
    assert d1 == ZSet({("a", 2, 0): 1})
    acc.step(d1)
    assert gb.group_count == 1

    # Delete both -> count hits 0 -> group deleted.
    d2 = gb.step(ZSet({("a", 5, 0): -1, ("a", -5, 0): -1}))
    assert d2 == ZSet({("a", 2, 0): -1})
    assert gb.group_count == 0
    acc.step(d2)
    assert acc.state == ZSet.empty()

    # Resurrect the same group later.
    d3 = gb.step(ZSet({("a", 7, 0): 1}))
    assert d3 == ZSet({("a", 1, 7): 1})
    assert gb.group_count == 1


def test_groupby_same_batch_insert_and_delete_emits_nothing() -> None:
    gb = GroupBy(key_cols=0, aggregates=(Count(), Sum(1)))
    delta = ZSet.from_batch(inserts=[("a", 10, 1)], deletes=[("a", 10, 1)])
    assert gb.step(delta) == ZSet.empty()
    assert gb.group_count == 0


def test_groupby_validation() -> None:
    with pytest.raises(ValueError):
        GroupBy(key_cols=(), aggregates=(Count(),))
    with pytest.raises(ValueError):
        GroupBy(key_cols=0, aggregates=())
    with pytest.raises(ValueError):
        Sum(-1)
    with pytest.raises(TypeError):
        gb = GroupBy(key_cols=0, aggregates=(Sum(0),))
        gb.step(ZSet({("not_an_int", 1, 2): 1}))


@given(batches=valid_batch_sequence(SCHEMA))
def test_groupby_count_and_multiple_sums_matches_sqlite(
    batches: list[ZSet],
) -> None:
    spec = TableSpec(
        "sales", (("region", "TEXT"), ("qty", "INTEGER"), ("cents", "INTEGER"))
    )
    table = BaseTable(arity=3)
    gb = GroupBy(key_cols=0, aggregates=(Count(), Sum(1), Sum(2)))
    acc = Accumulator()

    with SQLiteOracle([spec]) as oracle:
        for batch in batches:
            applied = table.apply(batch)
            acc.step(gb.step(applied))
            oracle.apply_delta("sales", applied)

            oracle.assert_matches(
                acc.state,
                "SELECT region, COUNT(*), SUM(qty), SUM(cents) "
                "FROM sales GROUP BY region",
            )


@given(batches=valid_batch_sequence(COMP_SCHEMA))
def test_groupby_composite_key_sum_only_matches_sqlite(
    batches: list[ZSet],
) -> None:
    spec = TableSpec(
        "ledger",
        (
            ("dept", "TEXT"),
            ("year", "INTEGER"),
            ("debit", "INTEGER"),
            ("credit", "INTEGER"),
        ),
    )
    table = BaseTable(arity=4)
    gb = GroupBy(key_cols=(0, 1), aggregates=(Sum(2), Sum(3)))
    acc = Accumulator()

    with SQLiteOracle([spec]) as oracle:
        for batch in batches:
            applied = table.apply(batch)
            acc.step(gb.step(applied))
            oracle.apply_delta("ledger", applied)

            oracle.assert_matches(
                acc.state,
                "SELECT dept, year, SUM(debit), SUM(credit) "
                "FROM ledger GROUP BY dept, year",
            )
