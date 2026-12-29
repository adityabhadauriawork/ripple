"""Stage 2 tests: Project operator unit, linearity, and SQLite oracle tests."""

from __future__ import annotations

import pytest
from hypothesis import given

from ripple import Accumulator, BaseTable, Project, ZSet
from tests.conftest import valid_batch_sequence, zset_strategy
from tests.oracle import SQLiteOracle, TableSpec

SCHEMA = ("INTEGER", "TEXT", "INTEGER")


def test_project_coalesces_colliding_weights() -> None:
    op = Project.columns(1)
    delta = ZSet({(1, "a", 10): 2, (2, "a", 20): 3, (3, "b", 10): 1})
    assert op.step(delta) == ZSet({("a",): 5, ("b",): 1})


def test_project_update_on_unprojected_column_cancels_to_empty() -> None:
    op = Project.columns(1)
    # Updating id/amount while keeping label="a" cancels -1 + 1 = 0.
    delta = ZSet.from_batch(updates=[((1, "a", 10), (99, "a", 500))])
    assert op.step(delta) == ZSet.empty()


def test_project_update_on_projected_column_emits_retract_and_insert() -> None:
    op = Project.columns(1, 2)
    delta = ZSet.from_batch(updates=[((1, "a", 10), (1, "b", 20))])
    assert op.step(delta) == ZSet({("a", 10): -1, ("b", 20): 1})


def test_project_columns_validation_and_reordering() -> None:
    with pytest.raises(ValueError):
        Project.columns()
    with pytest.raises(ValueError):
        Project.columns(-1)

    op = Project.columns(2, 0, 2)
    assert op.step(ZSet({(7, "x", 42): 2})) == ZSet({(42, 7, 42): 2})


@given(a=zset_strategy(SCHEMA), b=zset_strategy(SCHEMA))
def test_project_is_linear_over_zsets(a: ZSet, b: ZSet) -> None:
    op = Project.columns(1)
    assert op.step(a + b) == op.step(a) + op.step(b)
    assert op.step(-a) == -op.step(a)


@given(batches=valid_batch_sequence(SCHEMA))
def test_project_single_column_high_collision_matches_sqlite(
    batches: list[ZSet],
) -> None:
    spec = TableSpec(
        "orders", (("id", "INTEGER"), ("label", "TEXT"), ("amount", "INTEGER"))
    )
    table = BaseTable(arity=3)
    op = Project.columns(1)
    acc = Accumulator()

    with SQLiteOracle([spec]) as oracle:
        for batch in batches:
            applied = table.apply(batch)
            acc.step(op.step(applied))
            oracle.apply_delta("orders", applied)

            oracle.assert_matches(acc.state, "SELECT label FROM orders")


@given(batches=valid_batch_sequence(SCHEMA))
def test_project_reordered_subset_matches_sqlite(batches: list[ZSet]) -> None:
    spec = TableSpec(
        "orders", (("id", "INTEGER"), ("label", "TEXT"), ("amount", "INTEGER"))
    )
    table = BaseTable(arity=3)
    op = Project.columns(2, 1)
    acc = Accumulator()

    with SQLiteOracle([spec]) as oracle:
        for batch in batches:
            applied = table.apply(batch)
            acc.step(op.step(applied))
            oracle.apply_delta("orders", applied)

            oracle.assert_matches(acc.state, "SELECT amount, label FROM orders")
