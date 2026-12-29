# Milestone 2, Stages 1–2 — Handwritten SQL Lexer & Recursive-Descent Parser

## How It Works
- **Lexer (`ripple/sql/lexer.py`)**: Scans the SQL string character-by-character
  into `Token(kind, text, pos)` values, handling `--` comments, single-quoted
  strings with `''` escaping, integers, identifiers, and comparison operators
  (`=`, `!=`, `<>`, `<`, `<=`, `>`, `>=`). Floats and unknown characters raise
  `SQLParseError` with the exact character offset.
- **Parser (`ripple/sql/parser.py`)**: Handwritten recursive-descent parser
  producing frozen `@dataclass` AST nodes (`CreateTableStmt`,
  `CreateLiveViewStmt`, `SelectStmt`). Every unsupported feature (`NULL`,
  `LEFT`/`RIGHT`/`FULL`/`CROSS` joins, `OR`, `DISTINCT`, `SELECT *`,
  subqueries, `HAVING`, `ORDER BY`, `LIMIT`, `AVG`/`MIN`/`MAX`) is explicitly
  detected and rejected with a clear `SQLParseError`.

## Why It Was Designed This Way
1. **Zero dependencies**: Keeping `ripple/` standard-library-only makes the
   engine tiny, portable, and easy to reason about in interviews.
2. **Fail-fast, never guess**: Silent fallbacks or ignored clauses (like
   ignoring `ORDER BY` or `LEFT` in `LEFT JOIN`) produce wrong answers. Explicit
   rejections guarantee that if a query parses and plans, Ripple's semantics
   match SQLite's.

## Likely Interview Questions & Answers

**Q1: Why write a handwritten recursive-descent parser instead of using a parser generator or regex?**
> Regex cannot handle nested structure or give accurate error positions. A
> recursive-descent parser for this SQL subset is ~300 lines of readable Python,
> has zero dependencies, and lets us emit tailored error messages for every
> unsupported SQL feature.

**Q2: How do you handle negative integer literals like `WHERE x >= -100` without breaking subtraction later?**
> The lexer emits `MINUS` (`-`) and `INT` (`100`) as separate tokens, and
> `_parse_operand` combines `MINUS` followed by `INT` into `LiteralExpr(-100)`.
> That keeps the lexer context-free and clean.
