"""Semantic analyzer and symbol table validator for Dolphin Language (DPL) v0.1."""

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
from .errors import Diagnostic
from .stdlib import STDLIB_MODULES_SPEC, resolve_module_dependencies

SUPPORTED_VERSIONS = {"1.0"}

# Built-in function registry: name -> (min_args, max_args, description)
BUILTINS: Dict[str, Tuple[int, int, str]] = {
    "LEN": (1, 1, "Returns length of a string, list, or map."),
    "TO_NUM": (1, 1, "Converts a string or boolean to a number."),
    "TO_STR": (1, 1, "Converts any value to a string."),
    "TYPE": (1, 1, "Returns the DPL runtime type name as a string."),
    "ABS": (1, 1, "Returns the absolute value of a number."),
    "ROUND": (1, 2, "Rounds a number to optional decimal places."),
    "PUSH": (2, 2, "Appends a value to a list and returns the new length."),
    "POP": (1, 1, "Removes and returns the last element of a list."),
    "KEYS": (1, 1, "Returns a list of keys in a map."),
    "HAS": (2, 2, "Returns TRUE if a map contains the given key."),
    "CHAR_AT": (2, 2, "Returns the character at index in a string, or empty string."),
    "SUBSTR": (3, 3, "Returns substring from start (inclusive) to end (exclusive)."),
    "STR_FIND": (2, 2, "Returns index of substring or -1 if not found."),
    "JOIN": (2, 2, "Joins list elements into a string separated by delimiter."),
    "SPLIT": (2, 2, "Splits a string by delimiter into a list."),
    "IS_ALPHA": (1, 1, "Returns TRUE if single-character string is alphabetic."),
    "IS_DIGIT": (1, 1, "Returns TRUE if single-character string is an ASCII digit."),
    "IS_ALNUM": (1, 1, "Returns TRUE if single-character string is alphanumeric."),
    "ORD": (1, 1, "Returns Unicode code point of a single character."),
    "CHR": (1, 1, "Returns single character for a Unicode code point."),
    "JSON_STR": (1, 1, "Serializes a DPL value to canonical JSON text."),
}


@dataclass
class SymbolInfo:
    name: str
    kind: str  # "variable" | "function" | "parameter"
    scope: str
    line: int
    arity: Optional[int] = None
    used: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "scope": self.scope,
            "line": self.line,
            "arity": self.arity,
            "used": self.used,
        }


class SemanticAnalyzer:
    """Validates scopes, declarations, arity, version compatibility, and control flow."""

    def __init__(self) -> None:
        self.errors: List[Diagnostic] = []
        self.warnings: List[Diagnostic] = []
        self.scopes: List[Dict[str, SymbolInfo]] = []
        self.all_symbols: List[SymbolInfo] = []
        self.scope_names: List[str] = []
        self.function_depth = 0
        self.loop_depth = 0
        self.imported_modules: set[str] = set()

    def analyze(self, program: Program) -> Dict[str, Any]:
        # Validate language header version
        if program.version not in SUPPORTED_VERSIONS:
            self.warnings.append(
                Diagnostic(
                    stage="semantic",
                    severity="warning",
                    message=f"DPL version '{program.version}' differs from supported Core v0.1 spec ('1.0').",
                    line=program.line,
                    column=program.column,
                    hint="Use 'DOLPHIN 1.0' for full v0.1 compatibility.",
                )
            )

        if not program.app_name.strip():
            self.warnings.append(
                Diagnostic(
                    stage="semantic",
                    severity="warning",
                    message="APP name is empty.",
                    line=program.line,
                    column=program.column,
                )
            )

        self._push_scope("global")

        # Validate standard-library imports (bare identifiers like `IMPORT MATH`, `IMPORT AI`)
        for imp in program.imports:
            if not imp.path.endswith(".dpl") and "/" not in imp.path and "\\" not in imp.path:
                if imp.path in STDLIB_MODULES_SPEC:
                    _deps, dep_err = resolve_module_dependencies(imp.path, dpl_version=program.version)
                    if dep_err:
                        self.errors.append(
                            Diagnostic(
                                stage="semantic",
                                severity="error",
                                message=dep_err,
                                line=imp.line,
                                column=imp.column,
                            )
                        )
                    else:
                        self.imported_modules.add(imp.path)
                else:
                    self.errors.append(
                        Diagnostic(
                            stage="semantic",
                            severity="error",
                            message=f"Unknown standard library module '{imp.path}'.",
                            line=imp.line,
                            column=imp.column,
                            hint=f"Available standard library modules: {', '.join(sorted(STDLIB_MODULES_SPEC.keys()))}.",
                        )
                    )

        # Pass 1: hoist top-level function signatures so functions can call each other
        for fn in program.functions:
            self._declare_function(fn)

        # Pass 2: validate top-level function bodies
        for fn in program.functions:
            self._check_function_body(fn)

        # Pass 3: validate START block
        self._push_scope("START")
        self._check_block(program.start_body)
        self._pop_scope(check_unused=True)

        self._pop_scope(check_unused=False)

        return {
            "valid": len(self.errors) == 0,
            "errors": [d.to_dict() for d in self.errors],
            "warnings": [d.to_dict() for d in self.warnings],
            "symbols": [s.to_dict() for s in self.all_symbols],
        }

    def _push_scope(self, name: str) -> None:
        self.scopes.append({})
        self.scope_names.append(name)

    def _pop_scope(self, check_unused: bool) -> None:
        scope = self.scopes.pop()
        self.scope_names.pop()
        if check_unused:
            for sym in scope.values():
                if sym.kind == "variable" and not sym.used and not sym.name.startswith("_"):
                    self.warnings.append(
                        Diagnostic(
                            stage="semantic",
                            severity="warning",
                            message=f"Variable '{sym.name}' is declared but never read.",
                            line=sym.line,
                            column=1,
                        )
                    )

    def _declare_function(self, fn: FuncDecl) -> None:
        current = self.scopes[-1]
        if fn.name in BUILTINS:
            self.errors.append(
                Diagnostic(
                    stage="semantic",
                    severity="error",
                    message=f"Cannot redefine built-in function '{fn.name}'.",
                    line=fn.line,
                    column=fn.column,
                )
            )
            return
        if fn.name in current:
            prev = current[fn.name]
            self.errors.append(
                Diagnostic(
                    stage="semantic",
                    severity="error",
                    message=f"Duplicate declaration of '{fn.name}' (previously declared on line {prev.line}).",
                    line=fn.line,
                    column=fn.column,
                )
            )
            return
        sym = SymbolInfo(
            name=fn.name,
            kind="function",
            scope=self.scope_names[-1],
            line=fn.line,
            arity=len(fn.params),
            used=False,
        )
        current[fn.name] = sym
        self.all_symbols.append(sym)

    def _check_function_body(self, fn: FuncDecl) -> None:
        self.function_depth += 1
        self._push_scope(f"FUNC {fn.name}")
        for param in fn.params:
            sym = SymbolInfo(
                name=param,
                kind="parameter",
                scope=self.scope_names[-1],
                line=fn.line,
                used=False,
            )
            self.scopes[-1][param] = sym
            self.all_symbols.append(sym)
        self._check_block(fn.body)
        self._pop_scope(check_unused=False)
        self.function_depth -= 1

    def _declare_variable(self, name: str, line: int, col: int, allow_existing: bool = False) -> None:
        current = self.scopes[-1]
        if name in BUILTINS:
            self.errors.append(
                Diagnostic(
                    stage="semantic",
                    severity="error",
                    message=f"Variable name '{name}' conflicts with built-in function.",
                    line=line,
                    column=col,
                )
            )
            return
        if name in current:
            if allow_existing:
                return
            prev = current[name]
            self.errors.append(
                Diagnostic(
                    stage="semantic",
                    severity="error",
                    message=f"Variable '{name}' is already declared in this scope (line {prev.line}).",
                    line=line,
                    column=col,
                    hint=f"Use 'SET {name} = ...' or '{name} = ...' to reassign an existing variable.",
                )
            )
            return
        sym = SymbolInfo(
            name=name,
            kind="variable",
            scope=self.scope_names[-1],
            line=line,
            used=False,
        )
        current[name] = sym
        self.all_symbols.append(sym)

    def _resolve(self, name: str) -> Optional[SymbolInfo]:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return None

    def _check_block(self, statements: List[ASTNode]) -> None:
        for stmt in statements:
            self._check_stmt(stmt)

    def _check_stmt(self, stmt: ASTNode) -> None:
        if isinstance(stmt, LetStmt):
            self._check_expr(stmt.value)
            self._declare_variable(stmt.name, stmt.line, stmt.column)
        elif isinstance(stmt, AssignStmt):
            self._check_expr(stmt.value)
            sym = self._resolve(stmt.name)
            if sym is None:
                self.errors.append(
                    Diagnostic(
                        stage="semantic",
                        severity="error",
                        message=f"Cannot assign to undeclared variable '{stmt.name}'.",
                        line=stmt.line,
                        column=stmt.column,
                        hint=f"Declare it first using: LET {stmt.name} = ...",
                    )
                )
            elif sym.kind == "function":
                self.errors.append(
                    Diagnostic(
                        stage="semantic",
                        severity="error",
                        message=f"Cannot reassign function '{stmt.name}' as a variable.",
                        line=stmt.line,
                        column=stmt.column,
                    )
                )
        elif isinstance(stmt, PrintStmt):
            for expr in stmt.expressions:
                self._check_expr(expr)
        elif isinstance(stmt, InputStmt):
            if stmt.prompt is not None:
                self._check_expr(stmt.prompt)
            if self._resolve(stmt.name) is None:
                self._declare_variable(stmt.name, stmt.line, stmt.column, allow_existing=True)
        elif isinstance(stmt, IfStmt):
            for branch in stmt.branches:
                self._check_expr(branch.condition)
                self._push_scope("IF")
                self._check_block(branch.body)
                self._pop_scope(check_unused=True)
            if stmt.else_body is not None:
                self._push_scope("ELSE")
                self._check_block(stmt.else_body)
                self._pop_scope(check_unused=True)
        elif isinstance(stmt, IndexAssignStmt):
            self._check_expr(stmt.target)
            self._check_expr(stmt.index)
            self._check_expr(stmt.value)
        elif isinstance(stmt, RepeatStmt):
            self._check_expr(stmt.count)
            self.loop_depth += 1
            self._push_scope("REPEAT")
            self._check_block(stmt.body)
            self._pop_scope(check_unused=True)
            self.loop_depth -= 1
        elif isinstance(stmt, RepeatRangeStmt):
            self._check_expr(stmt.start)
            self._check_expr(stmt.end)
            self.loop_depth += 1
            self._push_scope("REPEAT")
            self._declare_variable(stmt.var_name, stmt.line, stmt.column)
            self.scopes[-1][stmt.var_name].used = True
            self._check_block(stmt.body)
            self._pop_scope(check_unused=True)
            self.loop_depth -= 1
        elif isinstance(stmt, WhileStmt):
            self._check_expr(stmt.condition)
            self.loop_depth += 1
            self._push_scope("WHILE")
            self._check_block(stmt.body)
            self._pop_scope(check_unused=True)
            self.loop_depth -= 1
        elif isinstance(stmt, BreakStmt):
            if self.loop_depth == 0:
                self.errors.append(
                    Diagnostic(
                        stage="semantic",
                        severity="error",
                        message="'BREAK' statement is only valid inside a loop.",
                        line=stmt.line,
                        column=stmt.column,
                    )
                )
        elif isinstance(stmt, ContinueStmt):
            if self.loop_depth == 0:
                self.errors.append(
                    Diagnostic(
                        stage="semantic",
                        severity="error",
                        message="'CONTINUE' statement is only valid inside a loop.",
                        line=stmt.line,
                        column=stmt.column,
                    )
                )
        elif isinstance(stmt, FuncDecl):
            self._declare_function(stmt)
            self._check_function_body(stmt)
        elif isinstance(stmt, ReturnStmt):
            if self.function_depth == 0:
                self.errors.append(
                    Diagnostic(
                        stage="semantic",
                        severity="error",
                        message="'RETURN' statement is only valid inside a 'FUNC' declaration.",
                        line=stmt.line,
                        column=stmt.column,
                    )
                )
            if stmt.value is not None:
                self._check_expr(stmt.value)
        elif isinstance(stmt, ExprStmt):
            self._check_expr(stmt.expression)

    def _check_expr(self, expr: ASTNode) -> None:
        if isinstance(expr, Literal):
            return
        if isinstance(expr, ListLiteral):
            for el in expr.elements:
                self._check_expr(el)
            return
        if isinstance(expr, MapLiteral):
            for k, v in expr.entries:
                self._check_expr(k)
                self._check_expr(v)
            return
        if isinstance(expr, IndexExpr):
            self._check_expr(expr.target)
            self._check_expr(expr.index)
            return
        if isinstance(expr, Identifier):
            sym = self._resolve(expr.name)
            if sym is None:
                self.errors.append(
                    Diagnostic(
                        stage="semantic",
                        severity="error",
                        message=f"Undeclared variable '{expr.name}'.",
                        line=expr.line,
                        column=expr.column,
                        hint=f"Declare '{expr.name}' with 'LET {expr.name} = ...' before using it.",
                    )
                )
            elif sym.kind == "function":
                self.errors.append(
                    Diagnostic(
                        stage="semantic",
                        severity="error",
                        message=f"Function '{expr.name}' must be called with parentheses: {expr.name}(...).",
                        line=expr.line,
                        column=expr.column,
                    )
                )
            else:
                sym.used = True
        elif isinstance(expr, UnaryOp):
            self._check_expr(expr.operand)
        elif isinstance(expr, BinaryOp):
            self._check_expr(expr.left)
            self._check_expr(expr.right)
        elif isinstance(expr, InputExpr):
            if expr.prompt is not None:
                self._check_expr(expr.prompt)
        elif isinstance(expr, CallExpr):
            for arg in expr.args:
                self._check_expr(arg)
            if "." in expr.callee:
                ns, fn_name = expr.callee.split(".", 1)
                mod_spec = STDLIB_MODULES_SPEC.get(ns)
                if mod_spec is not None:
                    if ns not in self.imported_modules:
                        self.errors.append(
                            Diagnostic(
                                stage="semantic",
                                severity="error",
                                message=f"Cannot call '{expr.callee}' without importing the {ns} standard library.",
                                line=expr.line,
                                column=expr.column,
                                hint=f"Add 'IMPORT {ns}' near the top of your program before START {{ ... }}.",
                            )
                        )
                        return
                    fn_spec = mod_spec.functions.get(fn_name)
                    if fn_spec is None:
                        avail = ", ".join(f"{ns}.{k}" for k in sorted(mod_spec.functions.keys()))
                        self.errors.append(
                            Diagnostic(
                                stage="semantic",
                                severity="error",
                                message=f"Unknown {ns} function '{expr.callee}'.",
                                line=expr.line,
                                column=expr.column,
                                hint=f"Supported functions: {avail}.",
                            )
                        )
                        return
                    count = len(expr.args)
                    if count < fn_spec.min_args or count > fn_spec.max_args:
                        expected = (
                            f"{fn_spec.min_args}"
                            if fn_spec.min_args == fn_spec.max_args
                            else f"{fn_spec.min_args}..{fn_spec.max_args}"
                        )
                        self.errors.append(
                            Diagnostic(
                                stage="semantic",
                                severity="error",
                                message=f"'{expr.callee}' expects {expected} argument(s), got {count}.",
                                line=expr.line,
                                column=expr.column,
                            )
                        )
                    return
                self.errors.append(
                    Diagnostic(
                        stage="semantic",
                        severity="error",
                        message=f"Unknown module namespace '{ns}' in '{expr.callee}'.",
                        line=expr.line,
                        column=expr.column,
                    )
                )
                return
            if expr.callee in BUILTINS:
                min_a, max_a, _ = BUILTINS[expr.callee]
                count = len(expr.args)
                if count < min_a or count > max_a:
                    expected = f"{min_a}" if min_a == max_a else f"{min_a}..{max_a}"
                    self.errors.append(
                        Diagnostic(
                            stage="semantic",
                            severity="error",
                            message=f"Built-in '{expr.callee}' expects {expected} argument(s), got {count}.",
                            line=expr.line,
                            column=expr.column,
                        )
                    )
                return
            sym = self._resolve(expr.callee)
            if sym is None:
                self.errors.append(
                    Diagnostic(
                        stage="semantic",
                        severity="error",
                        message=f"Call to undefined function '{expr.callee}'.",
                        line=expr.line,
                        column=expr.column,
                        hint=f"Define it using: FUNC {expr.callee}(...) {{ ... }}",
                    )
                )
            elif sym.kind != "function":
                self.errors.append(
                    Diagnostic(
                        stage="semantic",
                        severity="error",
                        message=f"'{expr.callee}' is a {sym.kind}, not a callable function.",
                        line=expr.line,
                        column=expr.column,
                    )
                )
            else:
                sym.used = True
                if sym.arity is not None and len(expr.args) != sym.arity:
                    self.errors.append(
                        Diagnostic(
                            stage="semantic",
                            severity="error",
                            message=f"Function '{expr.callee}' expects {sym.arity} argument(s), got {len(expr.args)}.",
                            line=expr.line,
                            column=expr.column,
                        )
                    )
