"""Handwritten recursive-descent SQL parser for Ripple's SQL subset."""

from __future__ import annotations

from ripple.sql.ast import (
    ColType,
    ColumnDef,
    ColumnRef,
    Comparison,
    CompOp,
    CountStar,
    CreateLiveViewStmt,
    CreateTableStmt,
    JoinClause,
    LiteralExpr,
    Operand,
    SelectExpr,
    SelectItem,
    SelectStmt,
    Statement,
    SumExpr,
    TableRef,
)
from ripple.sql.errors import SQLParseError
from ripple.sql.lexer import Token, TokenKind, tokenize

_RESERVED_KEYWORDS = frozenset(
    {
        "CREATE",
        "TABLE",
        "LIVE",
        "VIEW",
        "AS",
        "SELECT",
        "FROM",
        "INNER",
        "JOIN",
        "ON",
        "WHERE",
        "AND",
        "OR",
        "GROUP",
        "BY",
        "HAVING",
        "ORDER",
        "LIMIT",
        "DISTINCT",
        "LEFT",
        "RIGHT",
        "FULL",
        "OUTER",
        "CROSS",
        "UNION",
        "NULL",
        "NOT",
        "IS",
    }
)

_COMP_OPS: dict[TokenKind, CompOp] = {
    TokenKind.EQ: "=",
    TokenKind.NEQ: "!=",
    TokenKind.LT: "<",
    TokenKind.LTE: "<=",
    TokenKind.GT: ">",
    TokenKind.GTE: ">=",
}


class _Parser:
    def __init__(self, tokens: list[Token]) -> None:
        self._tokens = tokens
        self._idx = 0

    def _peek(self, offset: int = 0) -> Token:
        pos = min(self._idx + offset, len(self._tokens) - 1)
        return self._tokens[pos]

    def _advance(self) -> Token:
        tok = self._tokens[self._idx]
        if self._idx < len(self._tokens) - 1:
            self._idx += 1
        return tok

    def _match_kw(self, keyword: str) -> bool:
        tok = self._peek()
        if tok.kind == TokenKind.IDENT and tok.upper == keyword:
            self._advance()
            return True
        return False

    def _expect_kw(self, keyword: str) -> Token:
        tok = self._peek()
        if tok.kind == TokenKind.IDENT and tok.upper == keyword:
            return self._advance()
        raise SQLParseError(
            f"Expected keyword {keyword}, got {tok.text or tok.kind.name!r}",
            tok.pos,
        )

    def _expect(self, kind: TokenKind, label: str | None = None) -> Token:
        tok = self._peek()
        if tok.kind == kind:
            return self._advance()
        want = label if label is not None else kind.name
        raise SQLParseError(
            f"Expected {want}, got {tok.text or tok.kind.name!r}",
            tok.pos,
        )

    def _parse_ident(self, context: str = "identifier") -> str:
        tok = self._peek()
        if tok.kind != TokenKind.IDENT:
            raise SQLParseError(
                f"Expected {context}, got {tok.text or tok.kind.name!r}",
                tok.pos,
            )
        if tok.upper in _RESERVED_KEYWORDS:
            raise SQLParseError(
                f"Keyword {tok.upper!r} cannot be used as {context}",
                tok.pos,
            )
        self._advance()
        return tok.text

    def parse_statement(self) -> Statement:
        tok = self._peek()
        if tok.kind != TokenKind.IDENT:
            raise SQLParseError(
                f"Expected CREATE or SELECT, got {tok.text or tok.kind.name!r}",
                tok.pos,
            )
        kw = tok.upper
        if kw == "CREATE":
            stmt: Statement = self._parse_create()
        elif kw == "SELECT":
            stmt = self._parse_select()
        else:
            raise SQLParseError(
                f"Unsupported statement starting with {tok.text!r}; "
                "expected CREATE TABLE, CREATE LIVE VIEW, or SELECT",
                tok.pos,
            )

        # Optional trailing semicolon
        if self._peek().kind == TokenKind.SEMICOLON:
            self._advance()
        if self._peek().kind != TokenKind.EOF:
            extra = self._peek()
            raise SQLParseError(
                f"Unexpected token {extra.text or extra.kind.name!r} after statement",
                extra.pos,
            )
        return stmt

    def _parse_create(self) -> CreateTableStmt | CreateLiveViewStmt:
        self._expect_kw("CREATE")
        if self._match_kw("TABLE"):
            return self._parse_create_table()
        if self._match_kw("LIVE"):
            self._expect_kw("VIEW")
            return self._parse_create_live_view()
        tok = self._peek()
        raise SQLParseError(
            f"Unsupported CREATE target {tok.text or tok.kind.name!r}; "
            "expected CREATE TABLE or CREATE LIVE VIEW",
            tok.pos,
        )

    def _parse_create_table(self) -> CreateTableStmt:
        name = self._parse_ident("table name")
        self._expect(TokenKind.LPAREN, "'('")
        cols: list[ColumnDef] = []
        while True:
            col_name = self._parse_ident("column name")
            col_type = self._parse_col_type()
            # Optional NOT NULL (Ripple is always NOT NULL; reject explicit NULL)
            if self._match_kw("NOT"):
                self._expect_kw("NULL")
            elif self._match_kw("NULL"):
                raise SQLParseError(
                    "NULLable columns are not supported in Ripple",
                    self._peek(-1).pos,
                )
            cols.append(ColumnDef(col_name, col_type))
            if self._peek().kind == TokenKind.COMMA:
                self._advance()
                continue
            break
        self._expect(TokenKind.RPAREN, "')'")
        return CreateTableStmt(name=name, columns=tuple(cols))

    def _parse_col_type(self) -> ColType:
        tok = self._expect(TokenKind.IDENT, "column type (INTEGER or TEXT)")
        upper = tok.upper
        if upper in ("INTEGER", "INT"):
            return "INTEGER"
        if upper == "TEXT":
            return "TEXT"
        raise SQLParseError(
            f"Unsupported column type {tok.text!r}; only INTEGER and TEXT are supported",
            tok.pos,
        )

    def _parse_create_live_view(self) -> CreateLiveViewStmt:
        name = self._parse_ident("view name")
        self._expect_kw("AS")
        query = self._parse_select()
        return CreateLiveViewStmt(name=name, query=query)

    def _parse_select(self) -> SelectStmt:
        self._expect_kw("SELECT")
        if self._match_kw("DISTINCT"):
            raise SQLParseError(
                "SELECT DISTINCT is not supported", self._peek(-1).pos
            )
        if self._peek().kind == TokenKind.STAR:
            raise SQLParseError(
                "SELECT * is not supported; list columns explicitly",
                self._peek().pos,
            )

        select_items: list[SelectItem] = []
        while True:
            select_items.append(self._parse_select_item())
            if self._peek().kind == TokenKind.COMMA:
                self._advance()
                continue
            break

        self._expect_kw("FROM")
        if self._peek().kind == TokenKind.LPAREN:
            raise SQLParseError(
                "Subqueries in FROM are not supported", self._peek().pos
            )
        from_table = self._parse_table_ref()

        joins: list[JoinClause] = []
        while True:
            tok = self._peek()
            if tok.kind == TokenKind.IDENT and tok.upper in (
                "LEFT",
                "RIGHT",
                "FULL",
                "OUTER",
                "CROSS",
            ):
                raise SQLParseError(
                    f"{tok.upper} JOIN is not supported; only INNER JOIN is supported",
                    tok.pos,
                )
            if self._match_kw("INNER"):
                self._expect_kw("JOIN")
                joins.append(self._parse_join_clause())
            elif self._match_kw("JOIN"):
                joins.append(self._parse_join_clause())
            else:
                break

        where: tuple[Comparison, ...] = ()
        if self._match_kw("WHERE"):
            where = self._parse_where()

        group_by: tuple[ColumnRef, ...] = ()
        if self._match_kw("GROUP"):
            self._expect_kw("BY")
            gcols: list[ColumnRef] = []
            while True:
                gcols.append(self._parse_column_ref())
                if self._peek().kind == TokenKind.COMMA:
                    self._advance()
                    continue
                break
            group_by = tuple(gcols)

        # Explicitly reject unsupported trailing clauses with clear errors.
        next_tok = self._peek()
        if next_tok.kind == TokenKind.IDENT and next_tok.upper in (
            "HAVING",
            "ORDER",
            "LIMIT",
            "OFFSET",
            "UNION",
            "INTERSECT",
            "EXCEPT",
        ):
            raise SQLParseError(
                f"{next_tok.upper} clause is not supported", next_tok.pos
            )

        return SelectStmt(
            select_items=tuple(select_items),
            from_table=from_table,
            joins=tuple(joins),
            where=where,
            group_by=group_by,
        )

    def _parse_select_item(self) -> SelectItem:
        tok = self._peek()
        if tok.kind == TokenKind.LPAREN:
            raise SQLParseError("Subqueries are not supported", tok.pos)

        expr: SelectExpr
        if (
            tok.kind == TokenKind.IDENT
            and self._peek(1).kind == TokenKind.LPAREN
        ):
            func_name = tok.upper
            func_pos = tok.pos
            self._advance()  # func name
            self._advance()  # '('
            if func_name == "COUNT":
                if self._peek().kind != TokenKind.STAR:
                    raise SQLParseError(
                        "Only COUNT(*) is supported", self._peek().pos
                    )
                self._advance()
                self._expect(TokenKind.RPAREN, "')'")
                expr = CountStar()
            elif func_name == "SUM":
                col_ref = self._parse_column_ref()
                self._expect(TokenKind.RPAREN, "')'")
                expr = SumExpr(col_ref)
            else:
                raise SQLParseError(
                    f"Unsupported function {tok.text!r}; only COUNT(*) and SUM(col) are supported",
                    func_pos,
                )
        else:
            expr = self._parse_column_ref()

        alias: str | None = None
        if self._match_kw("AS"):
            alias = self._parse_ident("column alias")
        elif (
            self._peek().kind == TokenKind.IDENT
            and self._peek().upper not in _RESERVED_KEYWORDS
        ):
            alias = self._parse_ident("column alias")

        return SelectItem(expr=expr, alias=alias)

    def _parse_table_ref(self) -> TableRef:
        name = self._parse_ident("table name")
        alias: str | None = None
        if self._match_kw("AS"):
            alias = self._parse_ident("table alias")
        elif (
            self._peek().kind == TokenKind.IDENT
            and self._peek().upper not in _RESERVED_KEYWORDS
        ):
            alias = self._parse_ident("table alias")
        return TableRef(name=name, alias=alias)

    def _parse_join_clause(self) -> JoinClause:
        if self._peek().kind == TokenKind.LPAREN:
            raise SQLParseError(
                "Subqueries in JOIN are not supported", self._peek().pos
            )
        table = self._parse_table_ref()
        self._expect_kw("ON")
        left_col = self._parse_column_ref()
        op_tok = self._peek()
        if op_tok.kind != TokenKind.EQ:
            raise SQLParseError(
                f"Only equi-joins (=) are supported in ON, got {op_tok.text or op_tok.kind.name!r}",
                op_tok.pos,
            )
        self._advance()
        right_col = self._parse_column_ref()
        if self._match_kw("AND") or self._match_kw("OR"):
            raise SQLParseError(
                "Compound ON conditions are not supported; use a single equi-join key in ON and extra filters in WHERE",
                self._peek(-1).pos,
            )
        return JoinClause(table=table, left_col=left_col, right_col=right_col)

    def _parse_where(self) -> tuple[Comparison, ...]:
        comparisons: list[Comparison] = []
        while True:
            comparisons.append(self._parse_comparison())
            if self._match_kw("AND"):
                continue
            if self._match_kw("OR"):
                raise SQLParseError(
                    "OR in WHERE is not supported; only comparisons joined by AND are supported",
                    self._peek(-1).pos,
                )
            break
        return tuple(comparisons)

    def _parse_comparison(self) -> Comparison:
        if self._peek().kind == TokenKind.LPAREN:
            raise SQLParseError(
                "Parenthesized expressions/subqueries in WHERE are not supported",
                self._peek().pos,
            )
        if self._match_kw("NOT"):
            raise SQLParseError(
                "NOT in WHERE is not supported", self._peek(-1).pos
            )
        left = self._parse_operand()
        op_tok = self._peek()
        if op_tok.kind == TokenKind.IDENT and op_tok.upper in ("IS", "IN", "LIKE", "BETWEEN"):
            raise SQLParseError(
                f"Operator {op_tok.upper} in WHERE is not supported",
                op_tok.pos,
            )
        op = _COMP_OPS.get(op_tok.kind)
        if op is None:
            raise SQLParseError(
                f"Expected comparison operator (=, !=, <, <=, >, >=), "
                f"got {op_tok.text or op_tok.kind.name!r}",
                op_tok.pos,
            )
        self._advance()
        right = self._parse_operand()
        return Comparison(left=left, op=op, right=right)

    def _parse_operand(self) -> Operand:
        tok = self._peek()
        if tok.kind == TokenKind.LPAREN:
            raise SQLParseError("Subqueries are not supported", tok.pos)
        if tok.kind == TokenKind.IDENT and tok.upper == "NULL":
            raise SQLParseError("NULL is not supported in Ripple", tok.pos)
        if tok.kind == TokenKind.STRING:
            self._advance()
            return LiteralExpr(tok.text)
        if tok.kind == TokenKind.INT:
            self._advance()
            return LiteralExpr(int(tok.text))
        if tok.kind == TokenKind.MINUS:
            self._advance()
            num_tok = self._expect(TokenKind.INT, "integer literal after '-'")
            return LiteralExpr(-int(num_tok.text))
        return self._parse_column_ref()

    def _parse_column_ref(self) -> ColumnRef:
        first = self._parse_ident("column name")
        if self._peek().kind == TokenKind.DOT:
            self._advance()
            second = self._parse_ident("column name")
            return ColumnRef(table=first, column=second)
        return ColumnRef(table=None, column=first)


def parse_sql(sql: str) -> Statement:
    """Parse a single SQL statement into an AST node."""
    tokens = tokenize(sql)
    return _Parser(tokens).parse_statement()
