"""SQL planner: resolves schemas, type-checks, and compiles SelectStmt into Ripple operators."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from ripple.accumulator import Accumulator
from ripple.operators import Aggregate, Count, EquiJoin, Filter, GroupBy, Project, Sum
from ripple.sql.ast import (
    ColType,
    ColumnDef,
    ColumnRef,
    Comparison,
    CompOp,
    CountStar,
    LiteralExpr,
    Operand,
    SelectItem,
    SelectStmt,
    SumExpr,
)
from ripple.sql.errors import SQLPlanError
from ripple.types import Row, Value
from ripple.zset import ZSet


@dataclass(frozen=True)
class TableSchema:
    """Validated schema of a base table."""

    name: str
    columns: tuple[ColumnDef, ...]

    def __post_init__(self) -> None:
        if not self.columns:
            raise SQLPlanError(f"Table {self.name!r} must have at least one column")
        seen: set[str] = set()
        for col in self.columns:
            if col.name in seen:
                raise SQLPlanError(
                    f"Duplicate column name {col.name!r} in table {self.name!r}"
                )
            seen.add(col.name)

    @property
    def arity(self) -> int:
        return len(self.columns)

    def validate_row_types(self, row: Row) -> None:
        if len(row) != len(self.columns):
            raise ValueError(
                f"Table {self.name!r} expects {len(self.columns)} columns, got {len(row)}"
            )
        for idx, (col, val) in enumerate(zip(self.columns, row, strict=True)):
            if col.col_type == "INTEGER":
                if isinstance(val, bool) or not isinstance(val, int):
                    raise TypeError(
                        f"Column {self.name}.{col.name} (index {idx}) expects INTEGER, "
                        f"got {val!r} ({type(val).__name__})"
                    )
            elif col.col_type == "TEXT":
                if not isinstance(val, str):
                    raise TypeError(
                        f"Column {self.name}.{col.name} (index {idx}) expects TEXT, "
                        f"got {val!r} ({type(val).__name__})"
                    )


@dataclass(frozen=True)
class _Slot:
    table_alias: str
    col_name: str
    col_type: ColType


def _resolve_column(
    ref: ColumnRef, slots: list[_Slot], *, context: str = ""
) -> tuple[int, ColType]:
    matches: list[tuple[int, ColType]] = []
    for idx, slot in enumerate(slots):
        if ref.table is not None:
            if slot.table_alias == ref.table and slot.col_name == ref.column:
                matches.append((idx, slot.col_type))
        else:
            if slot.col_name == ref.column:
                matches.append((idx, slot.col_type))

    if not matches:
        name = f"{ref.table}.{ref.column}" if ref.table else ref.column
        suffix = f" in {context}" if context else ""
        raise SQLPlanError(f"Unknown column {name!r}{suffix}")
    if len(matches) > 1:
        raise SQLPlanError(
            f"Ambiguous column {ref.column!r}; qualify it with a table name or alias"
        )
    return matches[0]


def _make_comparison_fn(
    comp: Comparison, slots: list[_Slot]
) -> Callable[[Row], bool]:
    left_getter, left_type = _compile_operand(comp.left, slots)
    right_getter, right_type = _compile_operand(comp.right, slots)
    if left_type != right_type:
        raise SQLPlanError(
            f"Type mismatch in WHERE comparison: cannot compare {left_type} with {right_type}"
        )

    op: CompOp = comp.op
    if op == "=":
        return lambda r: left_getter(r) == right_getter(r)
    if op == "!=":
        return lambda r: left_getter(r) != right_getter(r)
    if op == "<":
        return lambda r: left_getter(r) < right_getter(r)  # type: ignore[operator]
    if op == "<=":
        return lambda r: left_getter(r) <= right_getter(r)  # type: ignore[operator]
    if op == ">":
        return lambda r: left_getter(r) > right_getter(r)  # type: ignore[operator]
    if op == ">=":
        return lambda r: left_getter(r) >= right_getter(r)  # type: ignore[operator]
    raise SQLPlanError(f"Unsupported comparison operator {op!r}")


def _compile_operand(
    operand: Operand, slots: list[_Slot]
) -> tuple[Callable[[Row], Value], ColType]:
    if isinstance(operand, LiteralExpr):
        val = operand.value
        col_type: ColType = "INTEGER" if isinstance(val, int) else "TEXT"
        return (lambda _r, v=val: v), col_type
    idx, col_type = _resolve_column(operand, slots, context="WHERE")
    return (lambda r, i=idx: r[i]), col_type


def _default_item_name(item: SelectItem) -> str:
    if item.alias is not None:
        return item.alias
    expr = item.expr
    if isinstance(expr, ColumnRef):
        return expr.column
    if isinstance(expr, CountStar):
        return "count"
    if isinstance(expr, SumExpr):
        return f"sum_{expr.column.column}"
    raise SQLPlanError(f"Unsupported select expression: {expr!r}")


class ViewPlan:
    """Compiled incremental execution plan for a live view."""

    def __init__(
        self,
        *,
        name: str,
        sql: str,
        source_tables: tuple[str, ...],
        output_columns: tuple[str, ...],
        join_steps: tuple[tuple[str, EquiJoin], ...],
        where_filter: Filter | None,
        groupby: GroupBy | None,
        final_project: Project,
        graph_nodes: list[dict[str, str]],
        graph_edges: list[dict[str, str]],
    ) -> None:
        self.name = name
        self.sql = sql
        self.source_tables = source_tables
        self.referenced_tables: frozenset[str] = frozenset(source_tables)
        self.output_columns = output_columns
        self._base_table_name = source_tables[0]
        self._join_steps = join_steps
        self._where_filter = where_filter
        self._groupby = groupby
        self._final_project = final_project
        self._accumulator = Accumulator()
        self._graph_nodes = graph_nodes
        self._graph_edges = graph_edges

    @property
    def state(self) -> ZSet:
        """Current materialized contents of the live view."""
        return self._accumulator.state

    def graph(self) -> dict[str, object]:
        """Return a JSON-serializable operator graph description."""
        return {
            "view": self.name,
            "nodes": list(self._graph_nodes),
            "edges": list(self._graph_edges),
        }

    def step(self, table_deltas: Mapping[str, ZSet]) -> ZSet:
        """Advance the view by one transaction batch and return the output delta."""
        empty = ZSet.empty()
        current = table_deltas.get(self._base_table_name, empty)

        for right_table_name, join_op in self._join_steps:
            right_delta = table_deltas.get(right_table_name, empty)
            current = join_op.step(current, right_delta)

        if self._where_filter is not None:
            current = self._where_filter.step(current)

        if self._groupby is not None:
            current = self._groupby.step(current)

        out_delta = self._final_project.step(current)
        if out_delta:
            self._accumulator.step(out_delta)
        return out_delta


def plan_select(
    *,
    name: str,
    sql: str,
    stmt: SelectStmt,
    catalog: Mapping[str, TableSchema],
) -> ViewPlan:
    """Validate and compile a SelectStmt into a ViewPlan over Milestone 1 operators."""
    graph_nodes: list[dict[str, str]] = []
    graph_edges: list[dict[str, str]] = []

    def _lookup_table(table_name: str) -> TableSchema:
        schema = catalog.get(table_name)
        if schema is None:
            raise SQLPlanError(f"Unknown table {table_name!r}")
        return schema

    # 1. FROM base table
    from_schema = _lookup_table(stmt.from_table.name)
    exposed_aliases: set[str] = {stmt.from_table.exposed_name}
    slots: list[_Slot] = [
        _Slot(stmt.from_table.exposed_name, col.name, col.col_type)
        for col in from_schema.columns
    ]
    source_tables: list[str] = [stmt.from_table.name]

    prev_node_id = f"scan_0"
    graph_nodes.append(
        {
            "id": prev_node_id,
            "kind": "TableScan",
            "label": f"{stmt.from_table.name}"
            + (
                f" AS {stmt.from_table.alias}"
                if stmt.from_table.alias is not None
                else ""
            ),
        }
    )

    # 2. Chained INNER equi-joins
    join_steps: list[tuple[str, EquiJoin]] = []
    for join_idx, jc in enumerate(stmt.joins):
        right_schema = _lookup_table(jc.table.name)
        right_alias = jc.table.exposed_name
        if right_alias in exposed_aliases:
            raise SQLPlanError(
                f"Duplicate table name or alias {right_alias!r} in FROM/JOIN; "
                "use distinct aliases for self-joins"
            )
        exposed_aliases.add(right_alias)
        right_slots = [
            _Slot(right_alias, col.name, col.col_type)
            for col in right_schema.columns
        ]

        # Resolve ON left_col = right_col: one side must belong to left (slots),
        # the other to right (right_slots).
        left_res: tuple[int, ColType] | None = None
        right_res: tuple[int, ColType] | None = None

        try:
            l_try = _resolve_column(jc.left_col, slots, context="JOIN ON")
            r_try = _resolve_column(jc.right_col, right_slots, context="JOIN ON")
            left_res, right_res = l_try, r_try
        except SQLPlanError:
            try:
                l_try = _resolve_column(jc.right_col, slots, context="JOIN ON")
                r_try = _resolve_column(jc.left_col, right_slots, context="JOIN ON")
                left_res, right_res = l_try, r_try
            except SQLPlanError as exc:
                raise SQLPlanError(
                    f"JOIN ON condition must equate one column from the left input "
                    f"with one column from {right_alias!r}"
                ) from exc

        left_slot_idx, left_type = left_res
        right_slot_idx, right_type = right_res
        if left_type != right_type:
            raise SQLPlanError(
                f"JOIN ON type mismatch: cannot join {left_type} with {right_type}"
            )

        join_op = EquiJoin.on_columns(left_slot_idx, right_slot_idx)
        join_steps.append((jc.table.name, join_op))
        source_tables.append(jc.table.name)
        slots.extend(right_slots)

        right_scan_id = f"scan_{join_idx + 1}"
        join_node_id = f"join_{join_idx}"
        graph_nodes.append(
            {
                "id": right_scan_id,
                "kind": "TableScan",
                "label": f"{jc.table.name}"
                + (f" AS {jc.table.alias}" if jc.table.alias is not None else ""),
            }
        )
        graph_nodes.append(
            {
                "id": join_node_id,
                "kind": "EquiJoin",
                "label": f"INNER JOIN {right_alias}",
            }
        )
        graph_edges.append({"from": prev_node_id, "to": join_node_id})
        graph_edges.append({"from": right_scan_id, "to": join_node_id})
        prev_node_id = join_node_id

    # 3. WHERE filter (conjunction of comparisons)
    where_filter: Filter | None = None
    if stmt.where:
        checks = tuple(_make_comparison_fn(c, slots) for c in stmt.where)
        where_filter = Filter(lambda row, fs=checks: all(fn(row) for fn in fs))
        filter_id = "filter_0"
        graph_nodes.append(
            {
                "id": filter_id,
                "kind": "Filter",
                "label": f"WHERE ({len(checks)} predicate{'s' if len(checks) != 1 else ''})",
            }
        )
        graph_edges.append({"from": prev_node_id, "to": filter_id})
        prev_node_id = filter_id

    # 4. GROUP BY + SELECT projection
    has_agg = any(
        isinstance(item.expr, (CountStar, SumExpr)) for item in stmt.select_items
    )
    has_group_by = bool(stmt.group_by)

    if has_agg and not has_group_by:
        raise SQLPlanError(
            "Aggregates (COUNT(*), SUM) require a GROUP BY clause"
        )
    if has_group_by and not has_agg:
        raise SQLPlanError(
            "GROUP BY without aggregates is not supported; include COUNT(*) or SUM(col)"
        )

    output_columns = tuple(_default_item_name(item) for item in stmt.select_items)
    groupby_op: GroupBy | None = None

    if has_group_by:
        # Resolve deduplicated group key slots in order.
        group_key_slots: list[int] = []
        key_slot_to_gb_pos: dict[int, int] = {}
        for gcol in stmt.group_by:
            slot_idx, _ = _resolve_column(gcol, slots, context="GROUP BY")
            if slot_idx not in key_slot_to_gb_pos:
                key_slot_to_gb_pos[slot_idx] = len(group_key_slots)
                group_key_slots.append(slot_idx)

        aggregates: list[Aggregate] = []
        proj_indices: list[int] = []
        num_keys = len(group_key_slots)

        for item in stmt.select_items:
            expr = item.expr
            if isinstance(expr, ColumnRef):
                slot_idx, _ = _resolve_column(expr, slots, context="SELECT")
                gb_pos = key_slot_to_gb_pos.get(slot_idx)
                if gb_pos is None:
                    raise SQLPlanError(
                        f"Column {expr.column!r} in SELECT must appear in GROUP BY"
                    )
                proj_indices.append(gb_pos)
            elif isinstance(expr, CountStar):
                agg_pos = num_keys + len(aggregates)
                aggregates.append(Count())
                proj_indices.append(agg_pos)
            elif isinstance(expr, SumExpr):
                slot_idx, col_type = _resolve_column(
                    expr.column, slots, context="SUM"
                )
                if col_type != "INTEGER":
                    raise SQLPlanError(
                        f"SUM({expr.column.column}) requires an INTEGER column, got {col_type}"
                    )
                agg_pos = num_keys + len(aggregates)
                aggregates.append(Sum(slot_idx))
                proj_indices.append(agg_pos)

        groupby_op = GroupBy(key_cols=group_key_slots, aggregates=aggregates)
        final_project = Project.columns(*proj_indices)

        gb_id = "groupby_0"
        graph_nodes.append(
            {
                "id": gb_id,
                "kind": "GroupBy",
                "label": f"GROUP BY ({len(group_key_slots)} key, {len(aggregates)} agg)",
            }
        )
        graph_edges.append({"from": prev_node_id, "to": gb_id})
        prev_node_id = gb_id
    else:
        proj_indices = []
        for item in stmt.select_items:
            assert isinstance(item.expr, ColumnRef)
            slot_idx, _ = _resolve_column(item.expr, slots, context="SELECT")
            proj_indices.append(slot_idx)
        final_project = Project.columns(*proj_indices)

    proj_id = "project_0"
    graph_nodes.append(
        {
            "id": proj_id,
            "kind": "Project",
            "label": f"SELECT ({', '.join(output_columns)})",
        }
    )
    graph_edges.append({"from": prev_node_id, "to": proj_id})

    return ViewPlan(
        name=name,
        sql=sql,
        source_tables=tuple(source_tables),
        output_columns=output_columns,
        join_steps=tuple(join_steps),
        where_filter=where_filter,
        groupby=groupby_op,
        final_project=final_project,
        graph_nodes=graph_nodes,
        graph_edges=graph_edges,
    )
