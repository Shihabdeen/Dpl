"""Sandboxed tree-walking interpreter for Dolphin Language (DPL) v0.1.

Strictly avoids Python eval/exec, OS calls, filesystem access, and network access.
Enforces hard caps on execution steps, loop iterations, call stack depth, and output size.
"""

from dataclasses import dataclass
import json
from typing import Any, Dict, List, Optional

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
from .ai_stdlib import DPLAIClient
from .errors import DPLRuntimeError
from .stdlib import ALL_STDLIB_MODULES, StdlibRuntime

MAX_STEPS = 50_000
MAX_LOOP_ITERATIONS = 10_000
MAX_CALL_DEPTH = 64
MAX_OUTPUT_LINES = 1_000
MAX_STRING_LEN = 16_384
MAX_COLLECTION_ITEMS = 25_000
MAX_TOTAL_OUTPUT_CHARS = 262_144  # 256 KB stdout buffer cap


class _ReturnSignal(Exception):
    def __init__(self, value: Any) -> None:
        self.value = value


class _BreakSignal(Exception):
    pass


class _ContinueSignal(Exception):
    pass


@dataclass
class _FunctionValue:
    decl: FuncDecl
    closure: "Environment"


class Environment:
    def __init__(self, parent: Optional["Environment"] = None) -> None:
        self.parent = parent
        self.values: Dict[str, Any] = {}

    def define(self, name: str, value: Any) -> None:
        self.values[name] = value

    def assign(self, name: str, value: Any, line: int, col: int) -> None:
        if name in self.values:
            self.values[name] = value
            return
        if self.parent is not None:
            self.parent.assign(name, value, line, col)
            return
        raise DPLRuntimeError(f"Undeclared variable '{name}'.", line=line, column=col)

    def get(self, name: str, line: int, col: int) -> Any:
        if name in self.values:
            return self.values[name]
        if self.parent is not None:
            return self.parent.get(name, line, col)
        raise DPLRuntimeError(f"Undeclared variable '{name}'.", line=line, column=col)


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _type_name(val: Any) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        return "BOOLEAN"
    if isinstance(val, (int, float)):
        return "NUMBER"
    if isinstance(val, str):
        return "STRING"
    if isinstance(val, list):
        return "LIST"
    if isinstance(val, dict):
        return "MAP"
    if isinstance(val, _FunctionValue):
        return "FUNCTION"
    return "UNKNOWN"


def _format_value(val: Any) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    if isinstance(val, list):
        return "[" + ", ".join(_format_value(v) for v in val) + "]"
    if isinstance(val, dict):
        items = ", ".join(f"{k}: {_format_value(v)}" for k, v in val.items())
        return "{" + items + "}"
    return str(val)


def _is_truthy(val: Any) -> bool:
    if val is None or val is False:
        return False
    if _is_number(val) and val == 0:
        return False
    if isinstance(val, (str, list, dict)) and len(val) == 0:
        return False
    return True


class Interpreter:
    """Executes a validated DPL v0.1 Program AST inside resource bounds."""

    def __init__(
        self,
        inputs: Optional[List[str]] = None,
        max_steps: int = MAX_STEPS,
        max_loop_iterations: int = MAX_LOOP_ITERATIONS,
        max_call_depth: int = MAX_CALL_DEPTH,
        max_string_len: int = MAX_STRING_LEN,
        max_collection_items: int = MAX_COLLECTION_ITEMS,
        max_output_chars: int = MAX_TOTAL_OUTPUT_CHARS,
        ai_client: Optional[DPLAIClient] = None,
        stdlib: Optional[StdlibRuntime] = None,
    ) -> None:
        self.inputs = list(inputs) if inputs else []
        self.input_index = 0
        self.output: List[str] = []
        self.output_chars = 0
        self.collection_items = 0
        self.steps = 0
        self.max_steps = max_steps
        self.max_loop_iterations = max_loop_iterations
        self.max_call_depth = max_call_depth
        self.max_string_len = max_string_len
        self.max_collection_items = max_collection_items
        self.max_output_chars = max_output_chars
        self.ai_client = ai_client
        self.stdlib = stdlib
        self.call_depth = 0
        self.global_env = Environment()
        self.start_env = Environment(self.global_env)

    def run(self, program: Program) -> Dict[str, Any]:
        if self.stdlib is None:
            imported = {imp.path for imp in program.imports if imp.path in ALL_STDLIB_MODULES}
            self.stdlib = StdlibRuntime(
                imported_modules=imported,
                max_string_len=self.max_string_len,
                max_collection_items=self.max_collection_items,
            )
        for fn in program.functions:
            self.global_env.define(fn.name, _FunctionValue(decl=fn, closure=self.global_env))

        self._exec_block(program.start_body, self.start_env)

        variables = [
            {
                "name": name,
                "type": _type_name(val),
                "value": _format_value(val),
            }
            for name, val in self.start_env.values.items()
            if not isinstance(val, _FunctionValue)
        ]

        return {
            "appName": program.app_name,
            "version": program.version,
            "output": self.output,
            "steps": self.steps,
            "inputsConsumed": self.input_index,
            "variables": variables,
        }

    def _tick(self, node: ASTNode) -> None:
        self.steps += 1
        if self.steps > self.max_steps:
            raise DPLRuntimeError(
                f"Execution step limit ({self.max_steps:,}) exceeded.",
                line=node.line,
                column=node.column,
                hint="Check for deeply nested loops or infinite recursion.",
            )

    def _emit_output(self, text: str, node: ASTNode) -> None:
        if len(self.output) >= MAX_OUTPUT_LINES:
            raise DPLRuntimeError(
                f"Output line limit ({MAX_OUTPUT_LINES:,}) exceeded.",
                line=node.line,
                column=node.column,
            )
        self.output_chars += len(text)
        if self.output_chars > self.max_output_chars:
            raise DPLRuntimeError(
                f"Output size limit ({self.max_output_chars:,} chars) exceeded.",
                line=node.line,
                column=node.column,
            )
        self.output.append(text)

    def _charge_items(self, count: int, node: ASTNode) -> None:
        self.collection_items += count
        if self.collection_items > self.max_collection_items:
            raise DPLRuntimeError(
                f"Memory allocation limit ({self.max_collection_items:,} collection items) exceeded.",
                line=node.line,
                column=node.column,
            )

    def _read_input(self, prompt_val: Optional[Any], node: ASTNode) -> str:
        if prompt_val is not None:
            self._emit_output(_format_value(prompt_val), node)
        if self.input_index < len(self.inputs):
            raw = str(self.inputs[self.input_index])
            self.input_index += 1
            return raw[: self.max_string_len]
        raise DPLRuntimeError(
            "Program requested INPUT, but no input value was provided.",
            line=node.line,
            column=node.column,
            hint="Enter one line per INPUT statement in the Program Input box before clicking Run.",
        )

    def _exec_block(self, statements: List[ASTNode], env: Environment) -> None:
        for stmt in statements:
            self._exec_stmt(stmt, env)

    def _exec_stmt(self, stmt: ASTNode, env: Environment) -> None:
        self._tick(stmt)

        if isinstance(stmt, LetStmt):
            val = self._eval_expr(stmt.value, env)
            env.define(stmt.name, val)
        elif isinstance(stmt, AssignStmt):
            val = self._eval_expr(stmt.value, env)
            env.assign(stmt.name, val, stmt.line, stmt.column)
        elif isinstance(stmt, PrintStmt):
            rendered = " ".join(_format_value(self._eval_expr(e, env)) for e in stmt.expressions)
            self._emit_output(rendered, stmt)
        elif isinstance(stmt, InputStmt):
            prompt_val = self._eval_expr(stmt.prompt, env) if stmt.prompt is not None else None
            val = self._read_input(prompt_val, stmt)
            if stmt.name in env.values:
                env.values[stmt.name] = val
            else:
                env.define(stmt.name, val)
        elif isinstance(stmt, IfStmt):
            for branch in stmt.branches:
                if _is_truthy(self._eval_expr(branch.condition, env)):
                    self._exec_block(branch.body, Environment(env))
                    return
            if stmt.else_body is not None:
                self._exec_block(stmt.else_body, Environment(env))
        elif isinstance(stmt, IndexAssignStmt):
            tgt = self._eval_expr(stmt.target, env)
            idx = self._eval_expr(stmt.index, env)
            val = self._eval_expr(stmt.value, env)
            if isinstance(tgt, list):
                if not _is_number(idx) or (isinstance(idx, float) and not idx.is_integer()):
                    raise DPLRuntimeError("LIST index must be an integer.", line=stmt.line, column=stmt.column)
                i = int(idx)
                if i < 0 or i >= len(tgt):
                    raise DPLRuntimeError(f"LIST index {i} out of bounds (len {len(tgt)}).", line=stmt.line, column=stmt.column)
                tgt[i] = val
            elif isinstance(tgt, dict):
                tgt[_format_value(idx)] = val
            else:
                raise DPLRuntimeError(
                    f"Cannot assign by index on {_type_name(tgt)}.",
                    line=stmt.line,
                    column=stmt.column,
                )
        elif isinstance(stmt, RepeatStmt):
            raw_count = self._eval_expr(stmt.count, env)
            if not _is_number(raw_count):
                raise DPLRuntimeError(
                    f"REPEAT count must be a NUMBER, got {_type_name(raw_count)}.",
                    line=stmt.line,
                    column=stmt.column,
                )
            if isinstance(raw_count, float) and not raw_count.is_integer():
                raise DPLRuntimeError(
                    f"REPEAT count must be a whole integer, got {raw_count}.",
                    line=stmt.line,
                    column=stmt.column,
                )
            count = int(raw_count)
            if count < 0:
                raise DPLRuntimeError(
                    f"REPEAT count cannot be negative ({count}).",
                    line=stmt.line,
                    column=stmt.column,
                )
            if count > self.max_loop_iterations:
                raise DPLRuntimeError(
                    f"REPEAT count ({count:,}) exceeds sandbox limit of {self.max_loop_iterations:,}.",
                    line=stmt.line,
                    column=stmt.column,
                )
            for _ in range(count):
                try:
                    self._exec_block(stmt.body, Environment(env))
                except _ContinueSignal:
                    continue
                except _BreakSignal:
                    break
        elif isinstance(stmt, RepeatRangeStmt):
            start_v = self._eval_expr(stmt.start, env)
            end_v = self._eval_expr(stmt.end, env)
            if not _is_number(start_v) or not _is_number(end_v):
                raise DPLRuntimeError(
                    "REPEAT range bounds (FROM / TO) must be NUMBER values.",
                    line=stmt.line,
                    column=stmt.column,
                )
            start_i, end_i = int(start_v), int(end_v)
            total = (end_i - start_i + 1) if end_i >= start_i else 0
            if total > self.max_loop_iterations:
                raise DPLRuntimeError(
                    f"REPEAT range ({total:,} iterations) exceeds sandbox limit of {self.max_loop_iterations:,}.",
                    line=stmt.line,
                    column=stmt.column,
                )
            for current in range(start_i, end_i + 1):
                loop_env = Environment(env)
                loop_env.define(stmt.var_name, current)
                try:
                    self._exec_block(stmt.body, loop_env)
                except _ContinueSignal:
                    continue
                except _BreakSignal:
                    break
        elif isinstance(stmt, WhileStmt):
            iterations = 0
            while _is_truthy(self._eval_expr(stmt.condition, env)):
                iterations += 1
                if iterations > self.max_loop_iterations:
                    raise DPLRuntimeError(
                        f"WHILE loop exceeded sandbox limit of {self.max_loop_iterations:,} iterations.",
                        line=stmt.line,
                        column=stmt.column,
                    )
                try:
                    self._exec_block(stmt.body, Environment(env))
                except _ContinueSignal:
                    continue
                except _BreakSignal:
                    break
        elif isinstance(stmt, BreakStmt):
            raise _BreakSignal()
        elif isinstance(stmt, ContinueStmt):
            raise _ContinueSignal()
        elif isinstance(stmt, FuncDecl):
            env.define(stmt.name, _FunctionValue(decl=stmt, closure=env))
        elif isinstance(stmt, ReturnStmt):
            val = self._eval_expr(stmt.value, env) if stmt.value is not None else None
            raise _ReturnSignal(val)
        elif isinstance(stmt, ExprStmt):
            self._eval_expr(stmt.expression, env)

    def _eval_expr(self, expr: ASTNode, env: Environment) -> Any:
        self._tick(expr)

        if isinstance(expr, Literal):
            return expr.value
        if isinstance(expr, ListLiteral):
            return [self._eval_expr(el, env) for el in expr.elements]
        if isinstance(expr, MapLiteral):
            result_map: Dict[str, Any] = {}
            for k_node, v_node in expr.entries:
                k_val = _format_value(self._eval_expr(k_node, env))
                result_map[k_val] = self._eval_expr(v_node, env)
            return result_map
        if isinstance(expr, IndexExpr):
            tgt = self._eval_expr(expr.target, env)
            idx = self._eval_expr(expr.index, env)
            if isinstance(tgt, list):
                if not _is_number(idx) or (isinstance(idx, float) and not idx.is_integer()):
                    raise DPLRuntimeError("LIST index must be an integer.", line=expr.line, column=expr.column)
                i = int(idx)
                if i < 0 or i >= len(tgt):
                    raise DPLRuntimeError(f"LIST index {i} out of bounds (len {len(tgt)}).", line=expr.line, column=expr.column)
                return tgt[i]
            if isinstance(tgt, dict):
                key = _format_value(idx)
                return tgt.get(key, None)
            if isinstance(tgt, str):
                if not _is_number(idx) or (isinstance(idx, float) and not idx.is_integer()):
                    raise DPLRuntimeError("STRING index must be an integer.", line=expr.line, column=expr.column)
                i = int(idx)
                if i < 0 or i >= len(tgt):
                    return ""
                return tgt[i]
            raise DPLRuntimeError(f"Cannot index into {_type_name(tgt)}.", line=expr.line, column=expr.column)
        if isinstance(expr, Identifier):
            return env.get(expr.name, expr.line, expr.column)
        if isinstance(expr, InputExpr):
            prompt_val = self._eval_expr(expr.prompt, env) if expr.prompt is not None else None
            return self._read_input(prompt_val, expr)
        if isinstance(expr, UnaryOp):
            val = self._eval_expr(expr.operand, env)
            if expr.operator == "-":
                if not _is_number(val):
                    raise DPLRuntimeError(
                        f"Unary '-' requires a NUMBER operand, got {_type_name(val)}.",
                        line=expr.line,
                        column=expr.column,
                    )
                return -val
            if expr.operator == "NOT":
                return not _is_truthy(val)
            raise DPLRuntimeError(f"Unknown unary operator '{expr.operator}'.", line=expr.line, column=expr.column)
        if isinstance(expr, BinaryOp):
            # Short-circuit logical operators
            if expr.operator == "AND":
                left = self._eval_expr(expr.left, env)
                if not _is_truthy(left):
                    return False
                return _is_truthy(self._eval_expr(expr.right, env))
            if expr.operator == "OR":
                left = self._eval_expr(expr.left, env)
                if _is_truthy(left):
                    return True
                return _is_truthy(self._eval_expr(expr.right, env))

            left = self._eval_expr(expr.left, env)
            right = self._eval_expr(expr.right, env)
            op = expr.operator

            if op == "+":
                if _is_number(left) and _is_number(right):
                    return left + right
                if isinstance(left, str) or isinstance(right, str):
                    combined = _format_value(left) + _format_value(right)
                    if len(combined) > self.max_string_len:
                        raise DPLRuntimeError(
                            f"String concatenation exceeds maximum length of {self.max_string_len} characters.",
                            line=expr.line,
                            column=expr.column,
                        )
                    return combined
                raise DPLRuntimeError(
                    f"Operator '+' cannot combine {_type_name(left)} and {_type_name(right)}.",
                    line=expr.line,
                    column=expr.column,
                )
            if op == "-":
                self._require_numbers(op, left, right, expr)
                return left - right
            if op == "*":
                self._require_numbers(op, left, right, expr)
                return left * right
            if op == "/":
                self._require_numbers(op, left, right, expr)
                if right == 0:
                    raise DPLRuntimeError(
                        "Division by zero.",
                        line=expr.line,
                        column=expr.column,
                        hint="Guard division with an IF divisor != 0 check.",
                    )
                res = left / right
                return int(res) if res.is_integer() else res
            if op == "%":
                self._require_numbers(op, left, right, expr)
                if right == 0:
                    raise DPLRuntimeError("Modulo by zero.", line=expr.line, column=expr.column)
                return left % right
            if op == "==":
                if _is_number(left) and _is_number(right):
                    return left == right
                return type(left) is type(right) and left == right
            if op == "!=":
                if _is_number(left) and _is_number(right):
                    return left != right
                return not (type(left) is type(right) and left == right)
            if op in ("<", "<=", ">", ">="):
                if (_is_number(left) and _is_number(right)) or (isinstance(left, str) and isinstance(right, str)):
                    if op == "<":
                        return left < right
                    if op == "<=":
                        return left <= right
                    if op == ">":
                        return left > right
                    return left >= right
                raise DPLRuntimeError(
                    f"Operator '{op}' cannot compare {_type_name(left)} and {_type_name(right)}.",
                    line=expr.line,
                    column=expr.column,
                )
            raise DPLRuntimeError(f"Unknown binary operator '{op}'.", line=expr.line, column=expr.column)
        if isinstance(expr, CallExpr):
            args = [self._eval_expr(a, env) for a in expr.args]
            return self._call_function(expr.callee, args, env, expr)

        raise DPLRuntimeError(f"Unsupported expression node: {expr.__class__.__name__}.", line=expr.line, column=expr.column)

    def _call_function(self, name: str, args: List[Any], env: Environment, node: CallExpr) -> Any:
        # AI Standard Library capability calls (`IMPORT AI`)
        if name.startswith("AI."):
            client = self.ai_client if self.ai_client is not None else DPLAIClient(handler=None)
            return client.invoke(name, args, line=node.line, column=node.column)

        # Modular Standard Library calls (`IMPORT MATH`, `IMPORT STRING`, etc.)
        if "." in name:
            rt = self.stdlib if self.stdlib is not None else StdlibRuntime()
            return rt.invoke(name, args, line=node.line, column=node.column)

        # Built-in functions
        if name == "LEN":
            if not isinstance(args[0], (str, list, dict)):
                raise DPLRuntimeError(
                    f"LEN() expects a STRING, LIST, or MAP argument, got {_type_name(args[0])}.",
                    line=node.line,
                    column=node.column,
                )
            return len(args[0])
        if name == "PUSH":
            if not isinstance(args[0], list):
                raise DPLRuntimeError(f"PUSH() expects a LIST, got {_type_name(args[0])}.", line=node.line, column=node.column)
            self._charge_items(1, node)
            args[0].append(args[1])
            return len(args[0])
        if name == "POP":
            if not isinstance(args[0], list):
                raise DPLRuntimeError(f"POP() expects a LIST, got {_type_name(args[0])}.", line=node.line, column=node.column)
            if len(args[0]) == 0:
                raise DPLRuntimeError("POP() called on an empty LIST.", line=node.line, column=node.column)
            return args[0].pop()
        if name == "KEYS":
            if not isinstance(args[0], dict):
                raise DPLRuntimeError(f"KEYS() expects a MAP, got {_type_name(args[0])}.", line=node.line, column=node.column)
            return list(args[0].keys())
        if name == "HAS":
            if not isinstance(args[0], dict):
                raise DPLRuntimeError(f"HAS() expects a MAP, got {_type_name(args[0])}.", line=node.line, column=node.column)
            return _format_value(args[1]) in args[0]
        if name == "CHAR_AT":
            if not isinstance(args[0], str) or not _is_number(args[1]):
                raise DPLRuntimeError("CHAR_AT() expects (STRING, NUMBER).", line=node.line, column=node.column)
            idx = int(args[1])
            return args[0][idx] if 0 <= idx < len(args[0]) else ""
        if name == "SUBSTR":
            if not isinstance(args[0], str) or not _is_number(args[1]) or not _is_number(args[2]):
                raise DPLRuntimeError("SUBSTR() expects (STRING, NUMBER, NUMBER).", line=node.line, column=node.column)
            return args[0][max(0, int(args[1])) : max(0, int(args[2]))]
        if name == "STR_FIND":
            if not isinstance(args[0], str) or not isinstance(args[1], str):
                raise DPLRuntimeError("STR_FIND() expects (STRING, STRING).", line=node.line, column=node.column)
            return args[0].find(args[1])
        if name == "JOIN":
            if not isinstance(args[0], list) or not isinstance(args[1], str):
                raise DPLRuntimeError("JOIN() expects (LIST, STRING).", line=node.line, column=node.column)
            joined = args[1].join(_format_value(v) for v in args[0])
            if len(joined) > self.max_string_len:
                raise DPLRuntimeError("JOIN() result exceeds maximum string length.", line=node.line, column=node.column)
            return joined
        if name == "SPLIT":
            if not isinstance(args[0], str) or not isinstance(args[1], str):
                raise DPLRuntimeError("SPLIT() expects (STRING, STRING).", line=node.line, column=node.column)
            return args[0].split(args[1]) if args[1] != "" else list(args[0])
        if name == "IS_ALPHA":
            return isinstance(args[0], str) and len(args[0]) > 0 and args[0].isalpha()
        if name == "IS_DIGIT":
            return isinstance(args[0], str) and len(args[0]) > 0 and args[0].isdigit()
        if name == "IS_ALNUM":
            return isinstance(args[0], str) and len(args[0]) > 0 and args[0].isalnum()
        if name == "ORD":
            if not isinstance(args[0], str) or len(args[0]) != 1:
                raise DPLRuntimeError("ORD() expects a single-character STRING.", line=node.line, column=node.column)
            return ord(args[0])
        if name == "CHR":
            if not _is_number(args[0]):
                raise DPLRuntimeError("CHR() expects a NUMBER.", line=node.line, column=node.column)
            return chr(int(args[0]))
        if name == "JSON_STR":
            serialized = json.dumps(args[0], ensure_ascii=False, separators=(",", ":"))
            if len(serialized) > self.max_string_len:
                raise DPLRuntimeError("JSON_STR() result exceeds maximum string length.", line=node.line, column=node.column)
            return serialized
        if name == "TO_NUM":
            val = args[0]
            if _is_number(val):
                return val
            if isinstance(val, bool):
                return 1 if val else 0
            if isinstance(val, str):
                stripped = val.strip()
                try:
                    return float(stripped) if "." in stripped else int(stripped)
                except ValueError:
                    raise DPLRuntimeError(
                        f"TO_NUM() could not convert string {val!r} to a NUMBER.",
                        line=node.line,
                        column=node.column,
                    )
            raise DPLRuntimeError(
                f"TO_NUM() cannot convert {_type_name(val)} to NUMBER.",
                line=node.line,
                column=node.column,
            )
        if name == "TO_STR":
            return _format_value(args[0])
        if name == "TYPE":
            return _type_name(args[0])
        if name == "ABS":
            if not _is_number(args[0]):
                raise DPLRuntimeError(
                    f"ABS() expects a NUMBER, got {_type_name(args[0])}.",
                    line=node.line,
                    column=node.column,
                )
            return abs(args[0])
        if name == "ROUND":
            if not _is_number(args[0]):
                raise DPLRuntimeError(
                    f"ROUND() expects a NUMBER, got {_type_name(args[0])}.",
                    line=node.line,
                    column=node.column,
                )
            if len(args) == 2:
                if not _is_number(args[1]):
                    raise DPLRuntimeError("ROUND() precision must be a NUMBER.", line=node.line, column=node.column)
                return round(args[0], int(args[1]))
            return round(args[0])

        # User-defined function
        fn_val = env.get(name, node.line, node.column)
        if not isinstance(fn_val, _FunctionValue):
            raise DPLRuntimeError(f"'{name}' is not callable.", line=node.line, column=node.column)
        if len(args) != len(fn_val.decl.params):
            raise DPLRuntimeError(
                f"Function '{name}' expects {len(fn_val.decl.params)} argument(s), got {len(args)}.",
                line=node.line,
                column=node.column,
            )
        if self.call_depth >= self.max_call_depth:
            raise DPLRuntimeError(
                f"Maximum call stack depth ({self.max_call_depth}) exceeded while calling '{name}'.",
                line=node.line,
                column=node.column,
                hint="Verify recursive functions have a valid base case.",
            )

        self.call_depth += 1
        try:
            call_env = Environment(fn_val.closure)
            for param, arg in zip(fn_val.decl.params, args):
                call_env.define(param, arg)
            try:
                self._exec_block(fn_val.decl.body, call_env)
            except _ReturnSignal as sig:
                return sig.value
            return None
        finally:
            self.call_depth -= 1

    @staticmethod
    def _require_numbers(op: str, left: Any, right: Any, node: ASTNode) -> None:
        if not (_is_number(left) and _is_number(right)):
            raise DPLRuntimeError(
                f"Operator '{op}' requires NUMBER operands, got {_type_name(left)} and {_type_name(right)}.",
                line=node.line,
                column=node.column,
            )
