"""Three-Address Code Intermediate Representation (IR) generator for DPL v0.1.

Designed as the target-independent bridge for future Android, Web, and native backends.
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from .ast_nodes import (
    ASTNode,
    AssignStmt,
    BinaryOp,
    BreakStmt,
    CallExpr,
    ContinueStmt,
    ExprStmt,
    FuncDecl,
    Identifier,
    IfStmt,
    IndexAssignStmt,
    IndexExpr,
    InputExpr,
    InputStmt,
    LetStmt,
    ListLiteral,
    Literal,
    MapLiteral,
    PrintStmt,
    Program,
    RepeatRangeStmt,
    RepeatStmt,
    ReturnStmt,
    UnaryOp,
    WhileStmt,
)


@dataclass
class IRInstruction:
    index: int
    op: str
    args: List[Any]
    target: Optional[str] = None
    line: int = 1

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "op": self.op,
            "target": self.target,
            "args": self.args,
            "line": self.line,
            "text": self.format(),
        }

    def format(self) -> str:
        if self.op == "LABEL":
            return f"{self.args[0]}:"
        formatted_args = ", ".join(repr(a) if isinstance(a, str) and not a.startswith(("t", "L", "$")) else str(a) for a in self.args)
        if self.target:
            return f"{self.target} = {self.op} {formatted_args}".strip()
        return f"{self.op} {formatted_args}".strip()


class IRGenerator:
    """Lowers a validated DPL AST into linear three-address IR instructions."""

    def __init__(self) -> None:
        self.instructions: List[IRInstruction] = []
        self._temp_counter = 0
        self._label_counter = 0
        self._loop_stack: List[Tuple[str, str]] = []  # (continue_label, break_label)

    def generate(self, program: Program) -> List[IRInstruction]:
        self._emit("HEADER", [program.version], line=program.line)
        self._emit("APP", [program.app_name], line=program.line)

        for fn in program.functions:
            self._gen_func(fn)

        self._emit("LABEL", ["L_START"], line=program.line)
        for stmt in program.start_body:
            self._gen_stmt(stmt)
        self._emit("HALT", [], line=program.line)
        return self.instructions

    def _new_temp(self) -> str:
        name = f"t{self._temp_counter}"
        self._temp_counter += 1
        return name

    def _new_label(self, prefix: str = "L") -> str:
        name = f"L_{prefix}_{self._label_counter}"
        self._label_counter += 1
        return name

    def _emit(self, op: str, args: List[Any], target: Optional[str] = None, line: int = 1) -> None:
        self.instructions.append(
            IRInstruction(index=len(self.instructions), op=op, args=args, target=target, line=line)
        )

    def _gen_func(self, fn: FuncDecl) -> None:
        self._emit("FUNC_BEGIN", [fn.name, *fn.params], line=fn.line)
        for stmt in fn.body:
            self._gen_stmt(stmt)
        self._emit("RET", ["NULL"], line=fn.line)
        self._emit("FUNC_END", [fn.name], line=fn.line)

    def _gen_stmt(self, stmt: ASTNode) -> None:
        if isinstance(stmt, LetStmt):
            val = self._gen_expr(stmt.value)
            self._emit("DECL_STORE", [val], target=f"${stmt.name}", line=stmt.line)
        elif isinstance(stmt, AssignStmt):
            val = self._gen_expr(stmt.value)
            self._emit("STORE", [val], target=f"${stmt.name}", line=stmt.line)
        elif isinstance(stmt, PrintStmt):
            vals = [self._gen_expr(e) for e in stmt.expressions]
            self._emit("PRINT", vals, line=stmt.line)
        elif isinstance(stmt, InputStmt):
            prompt_ref = self._gen_expr(stmt.prompt) if stmt.prompt is not None else "NULL"
            self._emit("INPUT", [prompt_ref], target=f"${stmt.name}", line=stmt.line)
        elif isinstance(stmt, IfStmt):
            end_label = self._new_label("ENDIF")
            for branch in stmt.branches:
                next_label = self._new_label("NEXT")
                cond = self._gen_expr(branch.condition)
                self._emit("JMP_IF_FALSE", [cond, next_label], line=branch.line)
                for s in branch.body:
                    self._gen_stmt(s)
                self._emit("JMP", [end_label], line=branch.line)
                self._emit("LABEL", [next_label], line=branch.line)
            if stmt.else_body is not None:
                for s in stmt.else_body:
                    self._gen_stmt(s)
            self._emit("LABEL", [end_label], line=stmt.line)
        elif isinstance(stmt, IndexAssignStmt):
            tgt = self._gen_expr(stmt.target)
            idx = self._gen_expr(stmt.index)
            val = self._gen_expr(stmt.value)
            self._emit("INDEX_SET", [tgt, idx, val], line=stmt.line)
        elif isinstance(stmt, RepeatStmt):
            limit = self._gen_expr(stmt.count)
            counter = self._new_temp()
            self._emit("LOAD_CONST", [0], target=counter, line=stmt.line)
            loop_label = self._new_label("LOOP")
            end_label = self._new_label("ENDLOOP")
            self._emit("LABEL", [loop_label], line=stmt.line)
            cond = self._new_temp()
            self._emit("CMP_LT", [counter, limit], target=cond, line=stmt.line)
            self._emit("JMP_IF_FALSE", [cond, end_label], line=stmt.line)
            self._loop_stack.append((loop_label, end_label))
            for s in stmt.body:
                self._gen_stmt(s)
            self._loop_stack.pop()
            self._emit("ADD", [counter, 1], target=counter, line=stmt.line)
            self._emit("JMP", [loop_label], line=stmt.line)
            self._emit("LABEL", [end_label], line=stmt.line)
        elif isinstance(stmt, RepeatRangeStmt):
            start_v = self._gen_expr(stmt.start)
            end_v = self._gen_expr(stmt.end)
            var_ref = f"${stmt.var_name}"
            self._emit("DECL_STORE", [start_v], target=var_ref, line=stmt.line)
            loop_label = self._new_label("RANGE")
            end_label = self._new_label("ENDRANGE")
            self._emit("LABEL", [loop_label], line=stmt.line)
            cond = self._new_temp()
            self._emit("CMP_LE", [var_ref, end_v], target=cond, line=stmt.line)
            self._emit("JMP_IF_FALSE", [cond, end_label], line=stmt.line)
            self._loop_stack.append((loop_label, end_label))
            for s in stmt.body:
                self._gen_stmt(s)
            self._loop_stack.pop()
            self._emit("ADD", [var_ref, 1], target=var_ref, line=stmt.line)
            self._emit("JMP", [loop_label], line=stmt.line)
            self._emit("LABEL", [end_label], line=stmt.line)
        elif isinstance(stmt, WhileStmt):
            loop_label = self._new_label("WHILE")
            end_label = self._new_label("ENDWHILE")
            self._emit("LABEL", [loop_label], line=stmt.line)
            cond = self._gen_expr(stmt.condition)
            self._emit("JMP_IF_FALSE", [cond, end_label], line=stmt.line)
            self._loop_stack.append((loop_label, end_label))
            for s in stmt.body:
                self._gen_stmt(s)
            self._loop_stack.pop()
            self._emit("JMP", [loop_label], line=stmt.line)
            self._emit("LABEL", [end_label], line=stmt.line)
        elif isinstance(stmt, BreakStmt):
            if self._loop_stack:
                self._emit("JMP", [self._loop_stack[-1][1]], line=stmt.line)
        elif isinstance(stmt, ContinueStmt):
            if self._loop_stack:
                self._emit("JMP", [self._loop_stack[-1][0]], line=stmt.line)
        elif isinstance(stmt, FuncDecl):
            skip_label = self._new_label("SKIPFUNC")
            self._emit("JMP", [skip_label], line=stmt.line)
            self._gen_func(stmt)
            self._emit("LABEL", [skip_label], line=stmt.line)
        elif isinstance(stmt, ReturnStmt):
            val = self._gen_expr(stmt.value) if stmt.value is not None else "NULL"
            self._emit("RET", [val], line=stmt.line)
        elif isinstance(stmt, ExprStmt):
            self._gen_expr(stmt.expression)

    def _gen_expr(self, expr: ASTNode) -> str:
        if isinstance(expr, Literal):
            tmp = self._new_temp()
            self._emit("LOAD_CONST", [expr.value], target=tmp, line=expr.line)
            return tmp
        if isinstance(expr, ListLiteral):
            refs = [self._gen_expr(el) for el in expr.elements]
            tmp = self._new_temp()
            self._emit("LIST_NEW", refs, target=tmp, line=expr.line)
            return tmp
        if isinstance(expr, MapLiteral):
            flat: List[Any] = []
            for k, v in expr.entries:
                flat.append(self._gen_expr(k))
                flat.append(self._gen_expr(v))
            tmp = self._new_temp()
            self._emit("MAP_NEW", flat, target=tmp, line=expr.line)
            return tmp
        if isinstance(expr, IndexExpr):
            tgt = self._gen_expr(expr.target)
            idx = self._gen_expr(expr.index)
            tmp = self._new_temp()
            self._emit("INDEX_GET", [tgt, idx], target=tmp, line=expr.line)
            return tmp
        if isinstance(expr, Identifier):
            tmp = self._new_temp()
            self._emit("LOAD", [f"${expr.name}"], target=tmp, line=expr.line)
            return tmp
        if isinstance(expr, UnaryOp):
            operand = self._gen_expr(expr.operand)
            tmp = self._new_temp()
            self._emit(f"UNOP_{expr.operator}", [operand], target=tmp, line=expr.line)
            return tmp
        if isinstance(expr, BinaryOp):
            left = self._gen_expr(expr.left)
            right = self._gen_expr(expr.right)
            tmp = self._new_temp()
            op_map = {
                "+": "ADD",
                "-": "SUB",
                "*": "MUL",
                "/": "DIV",
                "%": "MOD",
                "==": "CMP_EQ",
                "!=": "CMP_NE",
                "<": "CMP_LT",
                "<=": "CMP_LE",
                ">": "CMP_GT",
                ">=": "CMP_GE",
                "AND": "LOGIC_AND",
                "OR": "LOGIC_OR",
            }
            self._emit(op_map.get(expr.operator, expr.operator), [left, right], target=tmp, line=expr.line)
            return tmp
        if isinstance(expr, InputExpr):
            prompt_ref = self._gen_expr(expr.prompt) if expr.prompt is not None else "NULL"
            tmp = self._new_temp()
            self._emit("INPUT", [prompt_ref], target=tmp, line=expr.line)
            return tmp
        if isinstance(expr, CallExpr):
            arg_refs = [self._gen_expr(a) for a in expr.args]
            tmp = self._new_temp()
            self._emit("CALL", [expr.callee, *arg_refs], target=tmp, line=expr.line)
            return tmp
        return "NULL"
