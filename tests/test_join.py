"""Stage 3 tests: EquiJoin unit, bilinearity, index cleanup, and SQLite oracle tests."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from ripple import Accumulator, BaseTable, EquiJoin, ZSet
from tests.conftest import valid_batch_sequence
from tests.oracle import SQLiteOracle, TableSpec

LEFT_SCHEMA = ("INTEGER", "TEXT")
RIGHT_SCHEMA = ("INTEGER", "INTEGER")
COMP_LEFT_SCHEMA = ("INTEGER", "TEXT", "INTEGER")
COMP_RIGHT_SCHEMA = ("INTEGER", "TEXT", "TEXT")


def test_join_simultaneous_insert_and_simultaneous_delete() -> None:
    join = EquiJoin.on_columns(0, 0)
    acc = Accumulator()

    # Step 1: Insert matching rows on BOTH sides in the same batch (tests dA ⋈ dB).
    d1 = join.step(ZSet({(1, "a"): 1}), ZSet({(1, 100): 1}))
    assert d1 == ZSet({(1, "a", 1, 100): 1})
    acc.step(d1)
    assert acc.state == ZSet({(1, "a", 1, 100): 1})

    # Step 2: Delete matching rows on BOTH sides in the same batch.
    # dA⋈B (-1) + A⋈dB (-1) + dA⋈dB (+1) = -1.
    d2 = join.step(ZSet({(1, "a"): -1}), ZSet({(1, 100): -1}))
    assert d2 == ZSet({(1, "a", 1, 100): -1})
    acc.step(d2)
    assert acc.state == ZSet.empty()
    # Empty key buckets must be pruned from both indexes.
    assert join.left_key_count == 0
    assert join.right_key_count == 0


def test_join_many_to_many_duplicate_multiplicities() -> None:
    join = EquiJoin.on_columns(0, 0)
    # 2 copies on left, 3 copies on right -> 6 joined copies.
    d1 = join.step(ZSet({(1, "a"): 2}), ZSet({(1, 10): 3}))
    assert d1 == ZSet({(1, "a", 1, 10): 6})

    # Delete 1 copy from left -> loses 3 joined copies.
    d2 = join.step(ZSet({(1, "a"): -1}), ZSet.empty())
    assert d2 == ZSet({(1, "a", 1, 10): -3})


def test_join_update_changing_join_key() -> None:
    join = EquiJoin.on_columns(0, 0)
    acc = Accumulator()

    acc.step(
        join.step(
            ZSet({(1, "alice"): 1}),
            ZSet({(1, 10): 1, (2, 20): 1}),
        )
    )
    assert acc.state == ZSet({(1, "alice", 1, 10): 1})

    # Update alice's key from 1 to 2.
    delta_l = ZSet.from_batch(updates=[((1, "alice"), (2, "alice"))])
    out_delta = join.step(delta_l, ZSet.empty())
    assert out_delta == ZSet({(1, "alice", 1, 10): -1, (2, "alice", 2, 20): 1})
    acc.step(out_delta)
    assert acc.state == ZSet({(2, "alice", 2, 20): 1})


def test_join_same_batch_cancellation_emits_empty() -> None:
    join = EquiJoin.on_columns(0, 0)
    join.step(ZSet({(1, "a"): 1}), ZSet({(1, 10): 1}))
    cancel_l = ZSet.from_batch(inserts=[(1, "b")], deletes=[(1, "b")])
    cancel_r = ZSet.from_batch(inserts=[(1, 20)], deletes=[(1, 20)])
    assert join.step(cancel_l, cancel_r) == ZSet.empty()


@st.composite
def paired_batch_sequences(
    draw: st.DrawFn,
    left_schema: tuple[str, ...],
    right_schema: tuple[str, ...],
) -> list[tuple[ZSet, ZSet]]:
    """Generate paired sequences of valid batches that modify BOTH join sides."""
    n = draw(st.integers(min_value=1, max_value=8))
    left_batches = draw(
        valid_batch_sequence(left_schema, min_batches=n, max_batches=n)
    )
    right_batches = draw(
        valid_batch_sequence(right_schema, min_batches=n, max_batches=n)
    )
    return list(zip(left_batches, right_batches, strict=True))


@given(pairs=paired_batch_sequences(LEFT_SCHEMA, RIGHT_SCHEMA))
def test_equijoin_single_key_matches_sqlite(
    pairs: list[tuple[ZSet, ZSet]],
) -> None:
    specs = [
        TableSpec("a", (("k", "INTEGER"), ("label", "TEXT"))),
        TableSpec("b", (("k", "INTEGER"), ("val", "INTEGER"))),
    ]
    table_a = BaseTable(arity=2)
    table_b = BaseTable(arity=2)
    join = EquiJoin.on_columns(0, 0)
    acc = Accumulator()

    with SQLiteOracle(specs) as oracle:
        for da, db in pairs:
            applied_a = table_a.apply(da)
            applied_b = table_b.apply(db)
            acc.step(join.step(applied_a, applied_b))
            oracle.apply_delta("a", applied_a)
            oracle.apply_delta("b", applied_b)

            oracle.assert_matches(
                acc.state,
                "SELECT a.k, a.label, b.k, b.val FROM a INNER JOIN b ON a.k = b.k",
            )


@given(pairs=paired_batch_sequences(COMP_LEFT_SCHEMA, COMP_RIGHT_SCHEMA))
def test_equijoin_composite_key_matches_sqlite(
    pairs: list[tuple[ZSet, ZSet]],
) -> None:
    specs = [
        TableSpec("a", (("k1", "INTEGER"), ("k2", "TEXT"), ("x", "INTEGER"))),
        TableSpec("b", (("k1", "INTEGER"), ("k2", "TEXT"), ("y", "TEXT"))),
    ]
    table_a = BaseTable(arity=3)
    table_b = BaseTable(arity=3)
    join = EquiJoin.on_columns((0, 1), (0, 1))
    acc = Accumulator()

    with SQLiteOracle(specs) as oracle:
        for da, db in pairs:
            applied_a = table_a.apply(da)
            applied_b = table_b.apply(db)
            acc.step(join.step(applied_a, applied_b))
            oracle.apply_delta("a", applied_a)
            oracle.apply_delta("b", applied_b)

            oracle.assert_matches(
                acc.state,
                "SELECT a.k1, a.k2, a.x, b.k1, b.k2, b.y "
                "FROM a INNER JOIN b ON a.k1 = b.k1 AND a.k2 = b.k2",
            )
