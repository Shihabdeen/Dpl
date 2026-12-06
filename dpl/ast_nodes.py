"""Abstract Syntax Tree (AST) node definitions for Dolphin Language (DPL)."""

from dataclasses import dataclass, field, fields
from typing import Any, Dict, List, Optional, Tuple


class ASTNode:
    line: int
    column: int

    def to_dict(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {"node": self.__class__.__name__}
        for f in fields(self):  # type: ignore[arg-type]
            val = getattr(self, f.name)
            result[f.name] = _serialize(val)
        return result


def _serialize(value: Any) -> Any:
    if isinstance(value, ASTNode):
        return value.to_dict()
    if isinstance(value, list):
        return [_serialize(item) for item in value]
    if isinstance(value, tuple):
        return [_serialize(item) for item in value]
    return value


# --- Program Root & Imports ---


@dataclass
class ImportStmt(ASTNode):
    path: str
    line: int
    column: int


@dataclass
class Program(ASTNode):
    version: str
    app_name: str
    functions: List["FuncDecl"]
    start_body: List[ASTNode]
    line: int
    column: int
    imports: List[ImportStmt] = field(default_factory=list)


# --- Statements ---


@dataclass
class LetStmt(ASTNode):
    name: str
    value: ASTNode
    line: int
    column: int


@dataclass
class AssignStmt(ASTNode):
    name: str
    value: ASTNode
    line: int
    column: int


@dataclass
class IndexAssignStmt(ASTNode):
    target: ASTNode
    index: ASTNode
    value: ASTNode
    line: int
    column: int


@dataclass
class PrintStmt(ASTNode):
    expressions: List[ASTNode]
    line: int
    column: int


@dataclass
class InputStmt(ASTNode):
    name: str
    prompt: Optional[ASTNode]
    declare: bool
    line: int
    column: int


@dataclass
class IfBranch(ASTNode):
    condition: ASTNode
    body: List[ASTNode]
    line: int
    column: int


@dataclass
class IfStmt(ASTNode):
    branches: List[IfBranch]
    else_body: Optional[List[ASTNode]]
    line: int
    column: int


@dataclass
class RepeatStmt(ASTNode):
    count: ASTNode
    body: List[ASTNode]
    line: int
    column: int


@dataclass
class RepeatRangeStmt(ASTNode):
    var_name: str
    start: ASTNode
    end: ASTNode
    body: List[ASTNode]
    line: int
    column: int


@dataclass
class WhileStmt(ASTNode):
    condition: ASTNode
    body: List[ASTNode]
    line: int
    column: int


@dataclass
class BreakStmt(ASTNode):
    line: int
    column: int


@dataclass
class ContinueStmt(ASTNode):
    line: int
    column: int


@dataclass
class FuncDecl(ASTNode):
    name: str
    params: List[str]
    body: List[ASTNode]
    line: int
    column: int


@dataclass
class ReturnStmt(ASTNode):
    value: Optional[ASTNode]
    line: int
    column: int


@dataclass
class ExprStmt(ASTNode):
    expression: ASTNode
    line: int
    column: int


# --- Expressions ---


@dataclass
class Literal(ASTNode):
    value: Any
    literal_type: str  # "number" | "string" | "boolean" | "null"
    line: int
    column: int


@dataclass
class Identifier(ASTNode):
    name: str
    line: int
    column: int


@dataclass
class ListLiteral(ASTNode):
    elements: List[ASTNode]
    line: int
    column: int


@dataclass
class MapLiteral(ASTNode):
    entries: List[Tuple[ASTNode, ASTNode]]
    line: int
    column: int


@dataclass
class IndexExpr(ASTNode):
    target: ASTNode
    index: ASTNode
    line: int
    column: int


@dataclass
class UnaryOp(ASTNode):
    operator: str
    operand: ASTNode
    line: int
    column: int


@dataclass
class BinaryOp(ASTNode):
    operator: str
    left: ASTNode
    right: ASTNode
    line: int
    column: int


@dataclass
class CallExpr(ASTNode):
    callee: str
    args: List[ASTNode]
    line: int
    column: int


@dataclass
class InputExpr(ASTNode):
    prompt: Optional[ASTNode]
    line: int
    column: int
