"""Path-confined multi-file IMPORT module resolver for Dolphin Language (DPL).

Enforces strict directory confinement via os.path.realpath + os.sep boundary check,
blocks absolute paths and traversal outside base_dir, and detects circular imports.
"""

import os
from typing import List, Set

from .ast_nodes import FuncDecl, Program
from .errors import SemanticError
from .lexer import Lexer
from .parser import Parser
from .stdlib import ALL_STDLIB_MODULES


def resolve_imports(program: Program, base_dir: str) -> Program:
    """Resolve and merge top-level FUNC declarations from imported .dpl modules."""
    if not program.imports:
        return program

    base_real = os.path.realpath(base_dir)
    loaded_files: Set[str] = set()
    active_stack: List[str] = []
    merged_functions: List[FuncDecl] = []

    def _load_module(rel_path: str, current_dir: str, line: int, col: int) -> None:
        if rel_path in ALL_STDLIB_MODULES:
            return
        if not rel_path or os.path.isabs(rel_path):
            raise SemanticError(
                f"Invalid IMPORT path {rel_path!r}: must be a relative .dpl path.",
                line=line,
                column=col,
            )
        if not rel_path.endswith(".dpl"):
            raise SemanticError(
                f"Invalid IMPORT path {rel_path!r}: imported modules must end with '.dpl'.",
                line=line,
                column=col,
            )

        candidate = os.path.realpath(os.path.join(current_dir, rel_path))
        if not candidate.startswith(base_real + os.sep):
            raise SemanticError(
                f"IMPORT path {rel_path!r} escapes allowed module directory.",
                line=line,
                column=col,
            )
        if not os.path.isfile(candidate):
            raise SemanticError(
                f"Imported module {rel_path!r} not found.",
                line=line,
                column=col,
            )
        if candidate in active_stack:
            raise SemanticError(
                f"Circular IMPORT detected involving {rel_path!r}.",
                line=line,
                column=col,
            )
        if candidate in loaded_files:
            return

        active_stack.append(candidate)
        try:
            with open(candidate, "r", encoding="utf-8") as fh:
                src = fh.read()
            tokens = Lexer(src).tokenize()
            mod_prog = Parser(tokens, require_start=False).parse()
            mod_dir = os.path.dirname(candidate)
            for sub in mod_prog.imports:
                _load_module(sub.path, mod_dir, sub.line, sub.column)
            merged_functions.extend(mod_prog.functions)
            loaded_files.add(candidate)
        finally:
            active_stack.pop()

    for imp in program.imports:
        _load_module(imp.path, base_real, imp.line, imp.column)

    return Program(
        version=program.version,
        app_name=program.app_name,
        functions=[*merged_functions, *program.functions],
        start_body=program.start_body,
        line=program.line,
        column=program.column,
        imports=program.imports,
    )
