"""Token definitions and keyword registry for Dolphin Language (DPL) v0.1."""

from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict


class TokenType(str, Enum):
    # Header & Structure Keywords
    DOLPHIN = "DOLPHIN"
    APP = "APP"
    IMPORT = "IMPORT"
    START = "START"

    # Statement Keywords
    LET = "LET"
    SET = "SET"
    PRINT = "PRINT"
    INPUT = "INPUT"
    IF = "IF"
    ELSE = "ELSE"
    REPEAT = "REPEAT"
    TIMES = "TIMES"
    FROM = "FROM"
    TO = "TO"
    WHILE = "WHILE"
    BREAK = "BREAK"
    CONTINUE = "CONTINUE"
    FUNC = "FUNC"
    RETURN = "RETURN"

    # Boolean / Logical Keywords
    TRUE = "TRUE"
    FALSE = "FALSE"
    NULL = "NULL"
    AND = "AND"
    OR = "OR"
    NOT = "NOT"

    # Literals & Identifiers
    NUMBER = "NUMBER"
    STRING = "STRING"
    IDENT = "IDENT"

    # Operators
    PLUS = "PLUS"
    MINUS = "MINUS"
    STAR = "STAR"
    SLASH = "SLASH"
    PERCENT = "PERCENT"
    EQUAL = "EQUAL"
    EQUAL_EQUAL = "EQUAL_EQUAL"
    BANG_EQUAL = "BANG_EQUAL"
    LESS = "LESS"
    LESS_EQUAL = "LESS_EQUAL"
    GREATER = "GREATER"
    GREATER_EQUAL = "GREATER_EQUAL"

    # Delimiters
    LPAREN = "LPAREN"
    RPAREN = "RPAREN"
    LBRACE = "LBRACE"
    RBRACE = "RBRACE"
    LBRACKET = "LBRACKET"
    RBRACKET = "RBRACKET"
    COLON = "COLON"
    COMMA = "COMMA"
    DOT = "DOT"
    NEWLINE = "NEWLINE"
    EOF = "EOF"


KEYWORDS: Dict[str, TokenType] = {
    "DOLPHIN": TokenType.DOLPHIN,
    "APP": TokenType.APP,
    "IMPORT": TokenType.IMPORT,
    "START": TokenType.START,
    "LET": TokenType.LET,
    "SET": TokenType.SET,
    "PRINT": TokenType.PRINT,
    "INPUT": TokenType.INPUT,
    "IF": TokenType.IF,
    "ELSE": TokenType.ELSE,
    "REPEAT": TokenType.REPEAT,
    "TIMES": TokenType.TIMES,
    "FROM": TokenType.FROM,
    "TO": TokenType.TO,
    "WHILE": TokenType.WHILE,
    "BREAK": TokenType.BREAK,
    "CONTINUE": TokenType.CONTINUE,
    "FUNC": TokenType.FUNC,
    "RETURN": TokenType.RETURN,
    "TRUE": TokenType.TRUE,
    "FALSE": TokenType.FALSE,
    "NULL": TokenType.NULL,
    "AND": TokenType.AND,
    "OR": TokenType.OR,
    "NOT": TokenType.NOT,
}


@dataclass(frozen=True)
class Token:
    type: TokenType
    value: Any
    lexeme: str
    line: int
    column: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "type": self.type.value,
            "value": self.value,
            "lexeme": self.lexeme,
            "line": self.line,
            "column": self.column,
        }
