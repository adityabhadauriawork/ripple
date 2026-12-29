"""Milestone 2 Stage 4: randomized valid SQL query + data fuzzing against SQLite."""

from __future__ import annotations

from dataclasses import dataclass

from hypothesis import given
from hypothesis import strategies as st

from ripple import Database, ZSet
from tests.conftest import SMALL_INTS, SMALL_STRS, valid_batch_sequence
from tests.oracle import SQLiteOracle, TableSpec

T1_SPEC = TableSpec(
    "t1", (("k", "INTEGER"), ("tag", "TEXT"), ("v1", "INTEGER"), ("v2", "INTEGER"))
)
T2_SPEC = TableSpec("t2", (("k", "INTEGER"), ("grp", "TEXT"), ("w", "INTEGER")))
T3_SPEC = TableSpec("t3", (("grp", "TEXT"), ("score", "INTEGER")))

ALL_SPECS = (T1_SPEC, T2_SPEC, T3_SPEC)
COMP_OPS = ("=", "!=", "<>", "<", "<=", ">", ">=")


@dataclass(frozen=True)
class FuzzCase:
    select_sql: str
    create_after_first_batch: bool
    batches: list[dict[str, ZSet]]


@st.composite
def random_sql_and_batches(draw: st.DrawFn) -> FuzzCase:
    """Generate a random valid SQL query (0-2 joins, WHERE ANDs, optional GROUP BY) + batches."""
    num_joins = draw(st.integers(min_value=0, max_value=2))
    use_aliases = draw(st.booleans())

    a1 = "a" if use_aliases else "t1"
    a2 = "b" if use_aliases else "t2"
    a3 = "c" if use_aliases else "t3"

    from_clause = f"FROM t1 AS {a1}" if use_aliases else "FROM t1"
    active_cols: list[tuple[str, str]] = [
        (f"{a1}.k", "INTEGER"),
        (f"{a1}.tag", "TEXT"),
        (f"{a1}.v1", "INTEGER"),
        (f"{a1}.v2", "INTEGER"),
    ]
    join_clauses: list[str] = []

    if num_joins >= 1:
        swap = draw(st.booleans())
        on_cond = f"{a2}.k = {a1}.k" if swap else f"{a1}.k = {a2}.k"
        join_kw = "INNER JOIN" if draw(st.booleans()) else "JOIN"
        target = f"t2 {a2}" if use_aliases else "t2"
        join_clauses.append(f"{join_kw} {target} ON {on_cond}")
        active_cols.extend(
            [(f"{a2}.k", "INTEGER"), (f"{a2}.grp", "TEXT"), (f"{a2}.w", "INTEGER")]
        )

    if num_joins >= 2:
        swap = draw(st.booleans())
        on_cond = f"{a3}.grp = {a2}.grp" if swap else f"{a2}.grp = {a3}.grp"
        target = f"t3 AS {a3}" if use_aliases else "t3"
        join_clauses.append(f"INNER JOIN {target} ON {on_cond}")
        active_cols.extend([(f"{a3}.grp", "TEXT"), (f"{a3}.score", "INTEGER")])

    int_cols = [c for c, t in active_cols if t == "INTEGER"]
    str_cols = [c for c, t in active_cols if t == "TEXT"]

    # WHERE clause (0 to 3 AND-ed comparisons)
    num_preds = draw(st.integers(min_value=0, max_value=3))
    preds: list[str] = []
    for _ in range(num_preds):
        op = draw(st.sampled_from(COMP_OPS))
        if draw(st.booleans()) or not str_cols:
            lhs = draw(st.sampled_from(int_cols))
            if draw(st.booleans()):
                rhs = str(draw(SMALL_INTS))
            else:
                rhs = draw(st.sampled_from(int_cols))
            preds.append(f"{lhs} {op} {rhs}")
        else:
            lhs = draw(st.sampled_from(str_cols))
            lit = draw(SMALL_STRS)
            preds.append(f"{lhs} {op} '{lit}'")

    where_clause = f"WHERE {' AND '.join(preds)}" if preds else ""

    # SELECT + optional GROUP BY
    use_groupby = draw(st.booleans())
    if use_groupby:
        num_keys = draw(st.integers(min_value=1, max_value=2))
        key_cols = draw(
            st.lists(
                st.sampled_from([c for c, _ in active_cols]),
                min_size=num_keys,
                max_size=num_keys,
                unique=True,
            )
        )
        num_aggs = draw(st.integers(min_value=1, max_value=3))
        agg_exprs: list[str] = []
        for idx in range(num_aggs):
            if draw(st.booleans()):
                agg_exprs.append(f"COUNT(*) AS c{idx}")
            else:
                col = draw(st.sampled_from(int_cols))
                agg_exprs.append(f"SUM({col}) AS s{idx}")

        # Shuffle selected group keys and aggregates in arbitrary order.
        selected_keys = [k for k in key_cols if draw(st.booleans())] or [key_cols[0]]
        items = draw(st.permutations(selected_keys + agg_exprs))
        select_clause = f"SELECT {', '.join(items)}"
        group_clause = f"GROUP BY {', '.join(key_cols)}"
    else:
        num_sel = draw(st.integers(min_value=1, max_value=4))
        sel_cols = draw(
            st.lists(
                st.sampled_from([c for c, _ in active_cols]),
                min_size=num_sel,
                max_size=num_sel,
            )
        )
        select_clause = f"SELECT {', '.join(sel_cols)}"
        group_clause = ""

    parts = [select_clause, from_clause, *join_clauses, where_clause, group_clause]
    select_sql = " ".join(p for p in parts if p)

    # Generate synchronized batch sequences for all 3 tables.
    num_batches = draw(st.integers(min_value=2, max_value=6))
    b1 = draw(
        valid_batch_sequence(
            ("INTEGER", "TEXT", "INTEGER", "INTEGER"),
            min_batches=num_batches,
            max_batches=num_batches,
            max_ops_per_batch=6,
        )
    )
    b2 = draw(
        valid_batch_sequence(
            ("INTEGER", "TEXT", "INTEGER"),
            min_batches=num_batches,
            max_batches=num_batches,
            max_ops_per_batch=6,
        )
    )
    b3 = draw(
        valid_batch_sequence(
            ("TEXT", "INTEGER"),
            min_batches=num_batches,
            max_batches=num_batches,
            max_ops_per_batch=6,
        )
    )
    batches = [
        {"t1": b1[i], "t2": b2[i], "t3": b3[i]} for i in range(num_batches)
    ]
    create_after_first = draw(st.booleans())
    return FuzzCase(
        select_sql=select_sql,
        create_after_first_batch=create_after_first,
        batches=batches,
    )


@given(case=random_sql_and_batches())
def test_random_valid_sql_queries_match_sqlite(case: FuzzCase) -> None:
    db = Database()
    db.execute_ddl("CREATE TABLE t1 (k INTEGER, tag TEXT, v1 INTEGER, v2 INTEGER)")
    db.execute_ddl("CREATE TABLE t2 (k INTEGER, grp TEXT, w INTEGER)")
    db.execute_ddl("CREATE TABLE t3 (grp TEXT, score INTEGER)")

    view_ddl = f"CREATE LIVE VIEW fuzz_view AS {case.select_sql}"

    with SQLiteOracle(ALL_SPECS) as oracle:
        if not case.create_after_first_batch:
            db.execute_ddl(view_ddl)

        for idx, batch in enumerate(case.batches):
            db.apply(batch)
            for tname, delta in batch.items():
                oracle.apply_delta(tname, delta)

            if case.create_after_first_batch and idx == 0:
                db.execute_ddl(view_ddl)

            oracle.assert_matches(db.view_state("fuzz_view"), case.select_sql)
