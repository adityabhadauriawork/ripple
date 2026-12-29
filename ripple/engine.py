"""Single-process Ripple database tying together base tables, SQL DDL, and live views."""

from __future__ import annotations

from collections.abc import Mapping

from ripple.sql.ast import CreateLiveViewStmt, CreateTableStmt
from ripple.sql.errors import SQLPlanError
from ripple.sql.parser import parse_sql
from ripple.sql.planner import TableSchema, ViewPlan, plan_select
from ripple.table import BaseTable, InvalidDeltaError
from ripple.zset import ZSet


class Database:
    """In-memory incremental database with SQL DDL and live materialized views."""

    def __init__(self) -> None:
        self._schemas: dict[str, TableSchema] = {}
        self._tables: dict[str, BaseTable] = {}
        self._views: dict[str, ViewPlan] = {}

    @property
    def table_names(self) -> tuple[str, ...]:
        return tuple(self._tables.keys())

    @property
    def view_names(self) -> tuple[str, ...]:
        return tuple(self._views.keys())

    def table_schema(self, name: str) -> TableSchema:
        schema = self._schemas.get(name)
        if schema is None:
            raise SQLPlanError(f"Unknown table {name!r}")
        return schema

    def table_state(self, name: str) -> ZSet:
        table = self._tables.get(name)
        if table is None:
            raise SQLPlanError(f"Unknown table {name!r}")
        return table.state

    def table_weight(self, name: str, row: tuple[int | str, ...]) -> int:
        table = self._tables.get(name)
        if table is None:
            raise SQLPlanError(f"Unknown table {name!r}")
        return table.weight(row)

    def table_row_count(self, name: str) -> int:
        table = self._tables.get(name)
        if table is None:
            raise SQLPlanError(f"Unknown table {name!r}")
        return len(table)

    def view_state(self, name: str) -> ZSet:
        view = self._views.get(name)
        if view is None:
            raise SQLPlanError(f"Unknown live view {name!r}")
        return view.state

    def view_columns(self, name: str) -> tuple[str, ...]:
        view = self._views.get(name)
        if view is None:
            raise SQLPlanError(f"Unknown live view {name!r}")
        return view.output_columns

    def view_graph(self, name: str) -> dict[str, object]:
        view = self._views.get(name)
        if view is None:
            raise SQLPlanError(f"Unknown live view {name!r}")
        return view.graph()

    def view_sql(self, name: str) -> str:
        view = self._views.get(name)
        if view is None:
            raise SQLPlanError(f"Unknown live view {name!r}")
        return view.sql

    def execute_ddl(self, sql: str) -> str:
        """Execute a CREATE TABLE or CREATE LIVE VIEW statement.

        Returns the created table or view name.
        """
        stmt = parse_sql(sql)
        if isinstance(stmt, CreateTableStmt):
            if stmt.name in self._tables or stmt.name in self._views:
                raise SQLPlanError(f"Relation {stmt.name!r} already exists")
            schema = TableSchema(name=stmt.name, columns=stmt.columns)
            self._schemas[stmt.name] = schema
            self._tables[stmt.name] = BaseTable(arity=schema.arity)
            return stmt.name

        if isinstance(stmt, CreateLiveViewStmt):
            if stmt.name in self._views or stmt.name in self._tables:
                raise SQLPlanError(f"Relation {stmt.name!r} already exists")
            plan = plan_select(
                name=stmt.name,
                sql=sql,
                stmt=stmt.query,
                catalog=self._schemas,
            )
            # Materialize initial view state from existing base table contents.
            initial_deltas = {
                tname: self._tables[tname].state
                for tname in plan.referenced_tables
                if self._tables[tname].state
            }
            if initial_deltas:
                plan.step(initial_deltas)
            self._views[stmt.name] = plan
            return stmt.name

        raise SQLPlanError(
            "execute_ddl only accepts CREATE TABLE or CREATE LIVE VIEW statements"
        )

    def apply(self, changes: Mapping[str, ZSet]) -> dict[str, ZSet]:
        """Atomically apply deltas to one or more base tables and update all live views.

        Phase 1 validates every table name, row type, and non-negative multiplicity
        across ALL tables before any mutation happens.
        Returns a mapping of view_name -> output delta ZSet for every live view
        that emitted a non-empty delta.
        """
        # Phase 1: Validate all table deltas before mutating anything.
        for table_name, delta in changes.items():
            table = self._tables.get(table_name)
            schema = self._schemas.get(table_name)
            if table is None or schema is None:
                raise SQLPlanError(f"Unknown table {table_name!r}")
            for row, weight in delta.items():
                schema.validate_row_types(row)
                if table.weight(row) + weight < 0:
                    raise InvalidDeltaError(
                        f"Cannot delete row {row!r} from {table_name!r}: "
                        f"current weight is {table.weight(row)}, delta is {weight}"
                    )

        # Phase 2: Commit base table changes.
        changed_tables: set[str] = set()
        for table_name, delta in changes.items():
            if delta:
                self._tables[table_name].apply(delta)
                changed_tables.add(table_name)

        # Phase 3: Incrementally step all affected live views.
        view_deltas: dict[str, ZSet] = {}
        if not changed_tables:
            return view_deltas

        for view_name, plan in self._views.items():
            if plan.referenced_tables & changed_tables:
                out_delta = plan.step(changes)
                if out_delta:
                    view_deltas[view_name] = out_delta
        return view_deltas
