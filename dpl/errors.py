"""Structured compiler and runtime diagnostics for Dolphin Language (DPL)."""

from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass
class Diagnostic:
    stage: str
    severity: str  # "error" | "warning"
    message: str
    line: int
    column: int = 1
    hint: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "stage": self.stage,
            "severity": self.severity,
            "message": self.message,
            "line": self.line,
            "column": self.column,
        }
        if self.hint:
            payload["hint"] = self.hint
        return payload


class DPLError(Exception):
    """Base error for all DPL compiler and runtime failures."""

    stage: str = "compiler"

    def __init__(
        self,
        message: str,
        line: int = 1,
        column: int = 1,
        hint: Optional[str] = None,
    ) -> None:
        super().__init__(f"[{self.stage}] Line {line}, Col {column}: {message}")
        self.message = message
        self.line = line
        self.column = column
        self.hint = hint

    def to_diagnostic(self) -> Diagnostic:
        return Diagnostic(
            stage=self.stage,
            severity="error",
            message=self.message,
            line=self.line,
            column=self.column,
            hint=self.hint,
        )


class LexError(DPLError):
    stage = "lexer"


class ParseError(DPLError):
    stage = "parser"


class SemanticError(DPLError):
    stage = "semantic"


class DPLRuntimeError(DPLError):
    stage = "runtime"


class IRVerificationError(DPLError):
    stage = "compiler"

