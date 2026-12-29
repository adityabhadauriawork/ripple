"""Immutable AST node definitions for Ripple's SQL subset."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ripple.types import Value

type ColType = Literal["INTEGER", "TEXT"]
type CompOp = Literal["=", "!=", "<", "<=", ">", ">="]


@dataclass(frozen=True)
class ColumnDef:
    name: str
    col_type: ColType


@dataclass(frozen=True)
class CreateTableStmt:
    name: str
    columns: tuple[ColumnDef, ...]


@dataclass(frozen=True)
class ColumnRef:
    table: str | None
    column: str


@dataclass(frozen=True)
class CountStar:
    pass


@dataclass(frozen=True)
class SumExpr:
    column: ColumnRef


type SelectExpr = ColumnRef | CountStar | SumExpr


@dataclass(frozen=True)
class SelectItem:
    expr: SelectExpr
    alias: str | None = None


@dataclass(frozen=True)
class TableRef:
    name: str
    alias: str | None = None

    @property
    def exposed_name(self) -> str:
        return self.alias if self.alias is not None else self.name


@dataclass(frozen=True)
class JoinClause:
    table: TableRef
    left_col: ColumnRef
    right_col: ColumnRef


@dataclass(frozen=True)
class LiteralExpr:
    value: Value


type Operand = ColumnRef | LiteralExpr


@dataclass(frozen=True)
class Comparison:
    left: Operand
    op: CompOp
    right: Operand


@dataclass(frozen=True)
class SelectStmt:
    select_items: tuple[SelectItem, ...]
    from_table: TableRef
    joins: tuple[JoinClause, ...] = ()
    where: tuple[Comparison, ...] = ()
    group_by: tuple[ColumnRef, ...] = ()


@dataclass(frozen=True)
class CreateLiveViewStmt:
    name: str
    query: SelectStmt


type Statement = CreateTableStmt | CreateLiveViewStmt | SelectStmt
