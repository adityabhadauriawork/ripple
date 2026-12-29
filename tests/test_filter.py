"""Stage 1 tests: Filter operator unit, linearity, and SQLite oracle tests."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from ripple import Accumulator, BaseTable, Filter, ZSet
from tests.conftest import SMALL_INTS, SMALL_STRS, valid_batch_sequence, zset_strategy
from tests.oracle import SQLiteOracle, TableSpec

SCHEMA = ("INTEGER", "TEXT", "INTEGER")


def test_filter_update_boundary_transitions() -> None:
    op = Filter(lambda r: int(r[2]) > 0)

    # Non-matching -> matching: emits +1 for new row only.
    d1 = ZSet.from_batch(updates=[((1, "a", -2), (1, "a", 5))])
    assert op.step(d1) == ZSet({(1, "a", 5): 1})

    # Matching -> non-matching: emits -1 for old row only.
    d2 = ZSet.from_batch(updates=[((1, "a", 5), (1, "a", 0))])
    assert op.step(d2) == ZSet({(1, "a", 5): -1})

    # Non-matching -> non-matching: emits empty delta.
    d3 = ZSet.from_batch(updates=[((1, "a", 0), (1, "a", -3))])
    assert op.step(d3) == ZSet.empty()

    # Matching -> matching: emits -1 old, +1 new.
    d4 = ZSet.from_batch(updates=[((2, "b", 1), (2, "b", 2))])
    assert op.step(d4) == ZSet({(2, "b", 1): -1, (2, "b", 2): 1})


def test_filter_preserves_duplicates_and_negative_weights() -> None:
    op = Filter(lambda r: r[1] == "a")
    delta = ZSet({(1, "a", 10): 3, (2, "b", 10): 2, (3, "a", -1): -2})
    assert op.step(delta) == ZSet({(1, "a", 10): 3, (3, "a", -1): -2})


def test_filter_same_batch_cancellation_emits_empty() -> None:
    op = Filter(lambda r: int(r[0]) >= 0)
    delta = ZSet.from_batch(inserts=[(1, "a", 5)], deletes=[(1, "a", 5)])
    assert op.step(delta) == ZSet.empty()


@given(a=zset_strategy(SCHEMA), b=zset_strategy(SCHEMA), threshold=SMALL_INTS)
def test_filter_is_linear_over_zsets(a: ZSet, b: ZSet, threshold: int) -> None:
    op = Filter(lambda r: int(r[2]) >= threshold)
    assert op.step(a + b) == op.step(a) + op.step(b)
    assert op.step(-a) == -op.step(a)


@given(batches=valid_batch_sequence(SCHEMA), threshold=SMALL_INTS)
def test_filter_numeric_predicate_matches_sqlite(
    batches: list[ZSet], threshold: int
) -> None:
    spec = TableSpec(
        "orders", (("id", "INTEGER"), ("label", "TEXT"), ("amount", "INTEGER"))
    )
    table = BaseTable(arity=3)
    op = Filter(lambda r: int(r[2]) >= threshold)
    acc = Accumulator()

    with SQLiteOracle([spec]) as oracle:
        for batch in batches:
            applied = table.apply(batch)
            out_delta = op.step(applied)
            acc.step(out_delta)
            oracle.apply_delta("orders", applied)

            oracle.assert_matches(
                acc.state,
                "SELECT id, label, amount FROM orders WHERE amount >= ?",
                (threshold,),
            )


@given(
    batches=valid_batch_sequence(SCHEMA),
    target_label=SMALL_STRS,
    threshold=SMALL_INTS,
)
def test_filter_compound_predicate_matches_sqlite(
    batches: list[ZSet], target_label: str, threshold: int
) -> None:
    spec = TableSpec(
        "orders", (("id", "INTEGER"), ("label", "TEXT"), ("amount", "INTEGER"))
    )
    table = BaseTable(arity=3)
    op = Filter(lambda r: r[1] == target_label and int(r[2]) > threshold)
    acc = Accumulator()

    with SQLiteOracle([spec]) as oracle:
        for batch in batches:
            applied = table.apply(batch)
            acc.step(op.step(applied))
            oracle.apply_delta("orders", applied)

            oracle.assert_matches(
                acc.state,
                "SELECT id, label, amount FROM orders WHERE label = ? AND amount > ?",
                (target_label, threshold),
            )
