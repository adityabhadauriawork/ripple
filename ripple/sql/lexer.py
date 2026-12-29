"""Handwritten SQL lexer for Ripple."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto

from ripple.sql.errors import SQLParseError


class TokenKind(Enum):
    IDENT = auto()
    INT = auto()
    STRING = auto()
    COMMA = auto()
    DOT = auto()
    LPAREN = auto()
    RPAREN = auto()
    STAR = auto()
    SEMICOLON = auto()
    MINUS = auto()
    EQ = auto()
    NEQ = auto()
    LT = auto()
    LTE = auto()
    GT = auto()
    GTE = auto()
    EOF = auto()


@dataclass(frozen=True)
class Token:
    kind: TokenKind
    text: str
    pos: int

    @property
    def upper(self) -> str:
        return self.text.upper()


_SINGLE_CHAR_TOKENS: dict[str, TokenKind] = {
    ",": TokenKind.COMMA,
    ".": TokenKind.DOT,
    "(": TokenKind.LPAREN,
    ")": TokenKind.RPAREN,
    "*": TokenKind.STAR,
    ";": TokenKind.SEMICOLON,
    "-": TokenKind.MINUS,
    "=": TokenKind.EQ,
}


def tokenize(sql: str) -> list[Token]:
    """Tokenize a SQL string into a list of Tokens ending with EOF."""
    tokens: list[Token] = []
    n = len(sql)
    i = 0

    while i < n:
        ch = sql[i]

        # Skip whitespace
        if ch.isspace():
            i += 1
            continue

        # Skip -- line comments
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
            continue

        # Two-character comparison operators
        if ch == "!" and i + 1 < n and sql[i + 1] == "=":
            tokens.append(Token(TokenKind.NEQ, "!=", i))
            i += 2
            continue
        if ch == "<":
            if i + 1 < n and sql[i + 1] == "=":
                tokens.append(Token(TokenKind.LTE, "<=", i))
                i += 2
            elif i + 1 < n and sql[i + 1] == ">":
                tokens.append(Token(TokenKind.NEQ, "<>", i))
                i += 2
            else:
                tokens.append(Token(TokenKind.LT, "<", i))
                i += 1
            continue
        if ch == ">":
            if i + 1 < n and sql[i + 1] == "=":
                tokens.append(Token(TokenKind.GTE, ">=", i))
                i += 2
            else:
                tokens.append(Token(TokenKind.GT, ">", i))
                i += 1
            continue

        # Single-character punctuation / operators
        single = _SINGLE_CHAR_TOKENS.get(ch)
        if single is not None:
            tokens.append(Token(single, ch, i))
            i += 1
            continue

        # Single-quoted string literal ('...' with '' escape)
        if ch == "'":
            start = i
            i += 1
            chars: list[str] = []
            closed = False
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        chars.append("'")
                        i += 2
                    else:
                        i += 1
                        closed = True
                        break
                else:
                    chars.append(sql[i])
                    i += 1
            if not closed:
                raise SQLParseError("Unterminated string literal", start)
            tokens.append(Token(TokenKind.STRING, "".join(chars), start))
            continue

        # Integer literal (reject floats with clear error)
        if ch.isdigit():
            start = i
            while i < n and sql[i].isdigit():
                i += 1
            if i < n and sql[i] == ".":
                raise SQLParseError(
                    "Floating-point literals are not supported; use INTEGER values",
                    start,
                )
            tokens.append(Token(TokenKind.INT, sql[start:i], start))
            continue

        # Identifier or keyword
        if ch.isalpha() or ch == "_":
            start = i
            while i < n and (sql[i].isalnum() or sql[i] == "_"):
                i += 1
            tokens.append(Token(TokenKind.IDENT, sql[start:i], start))
            continue

        raise SQLParseError(f"Unexpected character {ch!r}", i)

    tokens.append(Token(TokenKind.EOF, "", n))
    return tokens
