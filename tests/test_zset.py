"""Stage 0 tests: ZSet algebra, BaseTable atomicity, Accumulator, and SQLite oracle."""

from __future__ import annotations

from collections import Counter

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ripple import Accumulator, BaseTable, InvalidDeltaError, ZSet
from tests.conftest import valid_batch_sequence, zset_strategy
from tests.oracle import SQLiteOracle, TableSpec

SCHEMA = ("INTEGER", "TEXT")


# ---------------------------------------------------------------------------
# ZSet unit tests
# ---------------------------------------------------------------------------


def test_zset_prunes_zero_weights() -> None:
    z = ZSet({(1, "a"): 2, (2, "b"): 0, (3, "c"): -1})
    assert len(z) == 2
    assert (2, "b") not in z
    assert z.weight((2, "b")) == 0
    assert z.weight((1, "a")) == 2
    assert z.weight((3, "c")) == -1


def test_zset_from_iterable_combines_and_cancels() -> None:
    z = ZSet([((1, "a"), 1), ((1, "a"), 2), ((2, "b"), 1), ((2, "b"), -1)])
    assert z == ZSet({(1, "a"): 3})
    assert (2, "b") not in z


def test_zset_from_batch_insert_delete_update_and_cancel() -> None:
    delta = ZSet.from_batch(
        inserts=[(1, "a"), (2, "b"), (3, "c")],
        deletes=[(2, "b"), (4, "d")],
        updates=[((1, "a"), (1, "x")), ((5, "e"), (5, "e"))],
    )
    # (1, "a"): +1 from insert, -1 from update old -> 0 (pruned)
    # (1, "x"): +1 from update new
    # (2, "b"): +1 from insert, -1 from delete -> 0 (pruned)
    # (3, "c"): +1
    # (4, "d"): -1
    # (5, "e"): -1 + 1 -> 0 (pruned)
    assert delta == ZSet({(1, "x"): 1, (3, "c"): 1, (4, "d"): -1})


def test_zset_rejects_bool_weights() -> None:
    with pytest.raises(TypeError):
        ZSet({(1, "a"): True})  # type: ignore[dict-item]
    with pytest.raises(TypeError):
        ZSet.from_rows([(1, "a")], weight=False)
    with pytest.raises(TypeError):
        _ = ZSet({(1, "a"): 1}) * True


def test_zset_to_multiset_rejects_negative_weights() -> None:
    z = ZSet({(1, "a"): 2, (2, "b"): -1})
    assert not z.is_non_negative()
    with pytest.raises(ValueError, match="negative weight"):
        z.to_multiset()


def test_zset_immutability_under_operations() -> None:
    a = ZSet({(1, "a"): 1})
    b = ZSet({(1, "a"): 2, (2, "b"): -1})
    c = a + b
    assert a == ZSet({(1, "a"): 1})
    assert b == ZSet({(1, "a"): 2, (2, "b"): -1})
    assert c == ZSet({(1, "a"): 3, (2, "b"): -1})


# ---------------------------------------------------------------------------
# ZSet algebraic property tests (Abelian group + Z-module laws)
# ---------------------------------------------------------------------------


@given(a=zset_strategy(SCHEMA), b=zset_strategy(SCHEMA))
def test_zset_addition_is_commutative(a: ZSet, b: ZSet) -> None:
    assert a + b == b + a


@given(a=zset_strategy(SCHEMA), b=zset_strategy(SCHEMA), c=zset_strategy(SCHEMA))
def test_zset_addition_is_associative(a: ZSet, b: ZSet, c: ZSet) -> None:
    assert (a + b) + c == a + (b + c)


@given(a=zset_strategy(SCHEMA))
def test_zset_identity_and_inverse(a: ZSet) -> None:
    zero = ZSet.empty()
    assert a + zero == a
    assert zero + a == a
    assert a + (-a) == zero
    assert a - a == zero
    assert all(w != 0 for _, w in a.items())


@given(a=zset_strategy(SCHEMA), b=zset_strategy(SCHEMA))
def test_zset_subtraction_matches_add_neg(a: ZSet, b: ZSet) -> None:
    assert a - b == a + (-b)
    assert (a - b) + b == a


@given(
    a=zset_strategy(SCHEMA),
    k=st.integers(min_value=-5, max_value=5),
    m=st.integers(min_value=-5, max_value=5),
)
def test_zset_scalar_multiplication_laws(a: ZSet, k: int, m: int) -> None:
    assert k * a == a * k
    assert (k + m) * a == (k * a) + (m * a)
    assert (k * m) * a == k * (m * a)
    assert 0 * a == ZSet.empty()
    assert 1 * a == a
    assert (-1) * a == -a


# ---------------------------------------------------------------------------
# BaseTable atomic validation tests
# ---------------------------------------------------------------------------


def test_base_table_rejects_deleting_missing_row_atomically() -> None:
    table = BaseTable(arity=2)
    table.apply(ZSet({(1, "a"): 1}))

    # Batch tries to insert (2, "b") AND delete nonexistent (99, "z").
    bad_batch = ZSet.from_batch(inserts=[(2, "b")], deletes=[(99, "z")])
    with pytest.raises(InvalidDeltaError):
        table.apply(bad_batch)

    # All-or-nothing: (2, "b") must NOT have been inserted.
    assert table.state == ZSet({(1, "a"): 1})


def test_base_table_rejects_over_deletion_atomically() -> None:
    table = BaseTable(arity=2)
    table.apply(ZSet({(1, "a"): 1}))

    bad_batch = ZSet({(2, "b"): 3, (1, "a"): -2})
    with pytest.raises(InvalidDeltaError):
        table.apply(bad_batch)

    assert table.state == ZSet({(1, "a"): 1})


def test_base_table_rejects_invalid_values_and_wrong_arity_atomically() -> None:
    table = BaseTable(arity=2)
    table.apply(ZSet({(1, "a"): 1}))

    # NULL (None) is forbidden.
    with pytest.raises(TypeError):
        table.apply(ZSet({(2, "b"): 1, (3, None): 1}))  # type: ignore[dict-item]
    assert table.state == ZSet({(1, "a"): 1})

    # bool is forbidden.
    with pytest.raises(TypeError):
        table.apply(ZSet({(True, "b"): 1}))
    assert table.state == ZSet({(1, "a"): 1})

    # Wrong arity is forbidden.
    with pytest.raises(ValueError):
        table.apply(ZSet({(1, "a", 2): 1}))
    assert table.state == ZSet({(1, "a"): 1})


def test_base_table_allows_same_batch_insert_and_delete_cancellation() -> None:
    table = BaseTable(arity=2)
    batch = ZSet.from_batch(inserts=[(1, "a")], deletes=[(1, "a")])
    applied = table.apply(batch)
    assert applied == ZSet.empty()
    assert table.state == ZSet.empty()


# ---------------------------------------------------------------------------
# Accumulator tests (derived Z-sets may hold negative weights)
# ---------------------------------------------------------------------------


def test_accumulator_allows_intermediate_negative_weights() -> None:
    acc = Accumulator()
    assert acc.step(ZSet({(1, "a"): -2})) == ZSet({(1, "a"): -2})
    assert acc.step(ZSet({(1, "a"): 3})) == ZSet({(1, "a"): 1})
    assert acc.state.to_multiset() == Counter({(1, "a"): 1})


# ---------------------------------------------------------------------------
# BaseTable + Accumulator vs SQLite oracle property test
# ---------------------------------------------------------------------------


@given(batches=valid_batch_sequence(SCHEMA))
def test_base_table_matches_sqlite_oracle(batches: list[ZSet]) -> None:
    spec = TableSpec("items", (("id", "INTEGER"), ("label", "TEXT")))
    table = BaseTable(arity=2)
    acc = Accumulator()

    with SQLiteOracle([spec]) as oracle:
        for batch in batches:
            applied = table.apply(batch)
            acc.step(applied)
            oracle.apply_delta("items", applied)

            assert table.state == acc.state
            oracle.assert_matches(table.state, "SELECT id, label FROM items")
