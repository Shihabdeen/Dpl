"""Self-hosting bootstrap & differential equivalence harness for Dolphin Language (DPL).

Compares:
  - Compiler A: Trusted Python reference compiler (dpl/lexer, parser, semantic, ir).
  - Compiler B: DPL self-hosting compiler (dpl/selfhost/compiler.dpl + 5 imported .dpl modules),
                executed on the trusted DPL runtime.

Performs:
  1. Differential equivalence across canonical valid & invalid DPL programs.
  2. True self-hosting bootstrap loop across all 6 DPL compiler modules:
       Stage 0: Compiler A compiles each module of B  -> IR_A
       Stage 1: Compiler B compiles each module of B  -> IR_B1
       Stage 2: Repeat B compiling each module of B   -> IR_B2
       Verify:  IR_A == IR_B1 == IR_B2 (deterministic SHA-256 fixpoint).
"""

import hashlib
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

_PACKAGE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PACKAGE_ROOT not in sys.path:
    sys.path.insert(0, _PACKAGE_ROOT)

from dpl.errors import DPLError  # noqa: E402
from dpl.extensions import SelfHostingCompilerSpec  # noqa: E402
from dpl.interpreter import Interpreter  # noqa: E402
from dpl.ir import IRGenerator, IRInstruction  # noqa: E402
from dpl.lexer import Lexer  # noqa: E402
from dpl.modules import resolve_imports  # noqa: E402
from dpl.parser import Parser  # noqa: E402
from dpl.semantic import SemanticAnalyzer  # noqa: E402
from dpl.tokens import TokenType  # noqa: E402
from dpl.vm import DPLVirtualMachine, IRVerifier  # noqa: E402

SELFHOST_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "selfhost")
SELFHOST_MODULES = [
    "ast.dpl",
    "lexer.dpl",
    "parser.dpl",
    "semantic.dpl",
    "ir.dpl",
    "compiler.dpl",
]

# Elevated limits used strictly when executing the trusted DPL self-hosting compiler itself
BOOTSTRAP_MAX_STEPS = 12_000_000
BOOTSTRAP_MAX_LOOPS = 1_000_000
BOOTSTRAP_MAX_CALL_DEPTH = 128
BOOTSTRAP_MAX_STRING_LEN = 4_000_000

CORPUS_PROGRAMS: List[Tuple[str, str, bool]] = [
    (
        "first_program",
        'DOLPHIN 1.0\nAPP "FirstProgram"\nSTART {\n  LET name = "Dolphin"\n  LET version = 1\n  PRINT name\n  PRINT version\n}\n',
        True,
    ),
    (
        "curly_quotes",
        "DOLPHIN 1.0\nAPP \u201cCurlyApp\u201d\nSTART {\n  LET msg = \u201cHello\u201d\n  PRINT msg\n}\n",
        True,
    ),
    (
        "arithmetic_logic",
        'DOLPHIN 1.0\nAPP "Math"\nSTART {\n  LET a = (2 + 3) * 4 - 6 / 2\n  LET ok = a >= 10 AND NOT FALSE\n  PRINT a, ok\n}\n',
        True,
    ),
    (
        "if_else_repeat",
        'DOLPHIN 1.0\nAPP "Flow"\nSTART {\n  LET sum = 0\n  REPEAT i FROM 1 TO 5 {\n    IF i % 2 == 0 {\n      sum = sum + i\n    } ELSE {\n      sum = sum + 1\n    }\n  }\n  REPEAT 2 TIMES {\n    PRINT sum\n  }\n}\n',
        True,
    ),
    (
        "functions_recursion",
        'DOLPHIN 1.0\nAPP "Rec"\nFUNC fact(n) {\n  IF n <= 1 {\n    RETURN 1\n  }\n  RETURN n * fact(n - 1)\n}\nSTART {\n  PRINT fact(5)\n}\n',
        True,
    ),
    (
        "collections_while",
        'DOLPHIN 1.0\nAPP "Cols"\nSTART {\n  LET arr = [10, 20, 30]\n  LET obj = {"k": "v", "n": 2}\n  LET i = 0\n  WHILE i < LEN(arr) {\n    IF i == 1 {\n      i = i + 1\n      CONTINUE\n    }\n    arr[i] = arr[i] + obj["n"]\n    i = i + 1\n  }\n  PRINT arr\n}\n',
        True,
    ),
    (
        "invalid_undeclared_var",
        'DOLPHIN 1.0\nAPP "Bad"\nSTART {\n  PRINT missingVar\n}\n',
        False,
    ),
    (
        "invalid_unterminated_str",
        'DOLPHIN 1.0\nAPP "BadStr"\nSTART {\n  LET s = "oops\n}\n',
        False,
    ),
    (
        "stdlib_math_string_bool",
        'DOLPHIN 1.0\nAPP "StdlibDemo"\nIMPORT MATH\nIMPORT STRING\nIMPORT BOOLEAN\nSTART {\n  LET r = MATH.SQRT(16)\n  LET u = STRING.UPPER("dolphin")\n  LET ok = BOOLEAN.AND(TRUE, r == 4)\n  PRINT u, r, ok\n}\n',
        True,
    ),
    (
        "stdlib_db_parameterized",
        'DOLPHIN 1.0\nAPP "DBDemo"\nIMPORT DB\nSTART {\n  LET rows = DB.QUERY("SELECT name FROM students WHERE id = ?", [1])\n  PRINT rows\n}\n',
        True,
    ),
    (
        "stdlib_ai_generate",
        'DOLPHIN 1.0\nAPP "AIDemo"\nIMPORT AI\nSTART {\n  LET ans = AI.GENERATE("Explain recursion")\n  PRINT ans\n}\n',
        True,
    ),
    (
        "invalid_unknown_stdlib",
        'DOLPHIN 1.0\nAPP "BadMod"\nIMPORT NO_SUCH_MODULE\nSTART {\n  PRINT 1\n}\n',
        False,
    ),
    (
        "invalid_unimported_stdlib",
        'DOLPHIN 1.0\nAPP "Unimported"\nSTART {\n  PRINT MATH.SQRT(9)\n}\n',
        False,
    ),
    (
        "invalid_stdlib_arity",
        'DOLPHIN 1.0\nAPP "BadArity"\nIMPORT MATH\nSTART {\n  PRINT MATH.SQRT(9, 2)\n}\n',
        False,
    ),
]


def verify_normalized_ir(normalized_ir: List[Dict[str, Any]]):
    """Reconstruct IRInstruction objects from normalized dicts and verify with IRVerifier."""
    objs = [
        IRInstruction(
            index=ins["index"],
            op=ins["op"],
            target=ins.get("target"),
            args=list(ins.get("args", [])),
            line=int(ins.get("line", 1)),
        )
        for ins in normalized_ir
    ]
    return IRVerifier().verify(objs)


def normalize_ir(instructions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Strip formatting-only fields so Compiler A and Compiler B IR share one canonical form."""
    normalized: List[Dict[str, Any]] = []
    for idx, ins in enumerate(instructions):
        normalized.append(
            {
                "index": idx,
                "op": ins["op"],
                "target": ins.get("target"),
                "args": ins.get("args", []),
                "line": ins.get("line", 1),
            }
        )
    return normalized


def hash_ir(normalized_ir: List[Dict[str, Any]]) -> str:
    canonical = json.dumps(normalized_ir, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def find_first_ir_diff(
    ir_a: List[Dict[str, Any]], ir_b: List[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    limit = min(len(ir_a), len(ir_b))
    for i in range(limit):
        if ir_a[i] != ir_b[i]:
            return {"index": i, "compilerA": ir_a[i], "compilerB": ir_b[i]}
    if len(ir_a) != len(ir_b):
        return {
            "index": limit,
            "compilerA": f"<length {len(ir_a)}>",
            "compilerB": f"<length {len(ir_b)}>",
        }
    return None


class DPLBootstrapVerifier(SelfHostingCompilerSpec):
    """Concrete implementation of SelfHostingCompilerSpec for Phase 9."""

    def __init__(self) -> None:
        self._compiler_b_program = None
        self._compiler_b_verified_ir = None

    def bootstrap_stage(self) -> int:
        # Stage 3: Complete front-end compiler (lexer, AST, parser, semantic, IR) written in DPL
        # and verified against Stage 0 Python reference compiler.
        return 3

    def verify_fixpoint(self, stage_a_ir: str, stage_b_ir: str) -> bool:
        return stage_a_ir == stage_b_ir

    def _load_compiler_b(self):
        if self._compiler_b_program is not None:
            return self._compiler_b_program
        entry_path = os.path.join(SELFHOST_DIR, "compiler.dpl")
        with open(entry_path, "r", encoding="utf-8") as fh:
            src = fh.read()
        tokens = Lexer(src).tokenize()
        prog = Parser(tokens, require_start=True).parse()
        resolved = resolve_imports(prog, SELFHOST_DIR)
        sem = SemanticAnalyzer().analyze(resolved)
        if not sem["valid"]:
            raise RuntimeError(f"Self-hosting compiler failed semantic check: {sem['errors']}")
        self._compiler_b_program = resolved
        return resolved

    def _load_compiler_b_vm(self):
        if self._compiler_b_verified_ir is not None:
            return self._compiler_b_verified_ir
        resolved = self._load_compiler_b()
        ir_list = IRGenerator().generate(resolved)
        self._compiler_b_verified_ir = IRVerifier().verify(ir_list)
        return self._compiler_b_verified_ir

    def compile_with_a(self, source: str, mode: str = "program") -> Dict[str, Any]:
        """Compile source using Compiler A (Python reference compiler)."""
        started = time.perf_counter()
        require_start = mode != "module"
        try:
            tokens = Lexer(source).tokenize()
            non_ws = sum(1 for t in tokens if t.type not in (TokenType.NEWLINE, TokenType.EOF))
            prog = Parser(tokens, require_start=require_start).parse()
            if mode == "program":
                sem = SemanticAnalyzer().analyze(prog)
                if not sem["valid"]:
                    return {
                        "ok": False,
                        "compiler": "python-ref-0.1.0",
                        "stageFailed": "semantic",
                        "appName": prog.app_name,
                        "version": prog.version,
                        "tokenCount": non_ws,
                        "symbolCount": len(sem["symbols"]),
                        "ir": [],
                        "irHash": "",
                        "errors": sem["errors"],
                        "durationMs": round((time.perf_counter() - started) * 1000, 2),
                    }
                sym_count = len(sem["symbols"])
            else:
                # For individual library modules, skip cross-module undefined-function errors
                sem = SemanticAnalyzer().analyze(prog)
                non_ext_errors = [
                    e for e in sem["errors"] if not e["message"].startswith("Call to undefined function ")
                ]
                if non_ext_errors:
                    return {
                        "ok": False,
                        "compiler": "python-ref-0.1.0",
                        "stageFailed": "semantic",
                        "appName": prog.app_name,
                        "version": prog.version,
                        "tokenCount": non_ws,
                        "symbolCount": len(sem["symbols"]),
                        "ir": [],
                        "irHash": "",
                        "errors": non_ext_errors,
                        "durationMs": round((time.perf_counter() - started) * 1000, 2),
                    }
                sym_count = len(sem["symbols"])

            raw_ir = [ins.to_dict() for ins in IRGenerator().generate(prog)]
            norm = normalize_ir(raw_ir)
            return {
                "ok": True,
                "compiler": "python-ref-0.1.0",
                "stageFailed": None,
                "appName": prog.app_name,
                "version": prog.version,
                "tokenCount": non_ws,
                "symbolCount": sym_count,
                "ir": norm,
                "irCount": len(norm),
                "irHash": hash_ir(norm),
                "errors": [],
                "durationMs": round((time.perf_counter() - started) * 1000, 2),
            }
        except DPLError as err:
            return {
                "ok": False,
                "compiler": "python-ref-0.1.0",
                "stageFailed": err.stage,
                "appName": None,
                "version": None,
                "tokenCount": 0,
                "symbolCount": 0,
                "ir": [],
                "irCount": 0,
                "irHash": "",
                "errors": [err.to_diagnostic().to_dict()],
                "durationMs": round((time.perf_counter() - started) * 1000, 2),
            }

    def compile_with_b(self, source: str, mode: str = "program", engine: str = "ast") -> Dict[str, Any]:
        """Compile source using Compiler B (DPL self-hosting compiler on AST or VM runtime)."""
        started = time.perf_counter()
        if engine == "vm":
            verified_ir = self._load_compiler_b_vm()
            vm = DPLVirtualMachine(
                inputs=[mode, source],
                max_steps=BOOTSTRAP_MAX_STEPS * 4,
                max_loop_iterations=BOOTSTRAP_MAX_LOOPS,
                max_call_depth=BOOTSTRAP_MAX_CALL_DEPTH,
                max_string_len=BOOTSTRAP_MAX_STRING_LEN,
                max_collection_items=500_000,
                max_output_chars=4_000_000,
            )
            run_res = vm.run(verified_ir)
        else:
            compiler_prog = self._load_compiler_b()
            interp = Interpreter(
                inputs=[mode, source],
                max_steps=BOOTSTRAP_MAX_STEPS,
                max_loop_iterations=BOOTSTRAP_MAX_LOOPS,
                max_call_depth=BOOTSTRAP_MAX_CALL_DEPTH,
                max_string_len=BOOTSTRAP_MAX_STRING_LEN,
                max_collection_items=500_000,
                max_output_chars=4_000_000,
            )
            run_res = interp.run(compiler_prog)
        if not run_res["output"]:
            raise RuntimeError("DPL self-hosting compiler produced no output.")
        parsed = json.loads(run_res["output"][0])
        norm = normalize_ir(parsed.get("ir", []))
        return {
            "ok": bool(parsed.get("ok")),
            "compiler": parsed.get("compiler", "dpl-selfhost-0.1.0"),
            "stageFailed": parsed.get("stageFailed"),
            "appName": parsed.get("appName"),
            "version": parsed.get("version"),
            "tokenCount": parsed.get("tokenCount", 0),
            "symbolCount": parsed.get("symbolCount", 0),
            "ir": norm,
            "irCount": len(norm),
            "irHash": hash_ir(norm) if parsed.get("ok") else "",
            "errors": parsed.get("errors", []),
            "steps": run_res["steps"],
            "durationMs": round((time.perf_counter() - started) * 1000, 2),
        }

    def compare_source(self, source: str, mode: str = "program", include_ir: bool = True) -> Dict[str, Any]:
        res_a = self.compile_with_a(source, mode=mode)
        res_b = self.compile_with_b(source, mode=mode)

        if res_a["ok"] and res_b["ok"]:
            exact_match = self.verify_fixpoint(res_a["irHash"], res_b["irHash"])
            diff = None if exact_match else find_first_ir_diff(res_a["ir"], res_b["ir"])
        elif (not res_a["ok"]) and (not res_b["ok"]):
            line_a = res_a["errors"][0]["line"] if res_a["errors"] else -1
            line_b = res_b["errors"][0]["line"] if res_b["errors"] else -1
            exact_match = res_a["stageFailed"] == res_b["stageFailed"] and line_a == line_b
            diff = None if exact_match else {
                "compilerA": res_a["errors"][0] if res_a["errors"] else None,
                "compilerB": res_b["errors"][0] if res_b["errors"] else None,
            }
        else:
            exact_match = False
            diff = {
                "compilerA": "ok" if res_a["ok"] else res_a["errors"],
                "compilerB": "ok" if res_b["ok"] else res_b["errors"],
            }

        if not include_ir:
            res_a = {k: v for k, v in res_a.items() if k != "ir"}
            res_b = {k: v for k, v in res_b.items() if k != "ir"}

        return {
            "ok": True,
            "equivalent": exact_match,
            "compilerA": res_a,
            "compilerB": res_b,
            "firstDiff": diff,
        }

    def run_full_bootstrap(self) -> Dict[str, Any]:
        """Run full corpus comparison + Stage 0/1/2 self-hosting fixpoint verification."""
        started = time.perf_counter()

        # 1. Corpus equivalence (Compiler A vs Compiler B)
        corpus_results: List[Dict[str, Any]] = []
        for name, src, expect_ok in CORPUS_PROGRAMS:
            cmp_res = self.compare_source(src, mode="program", include_ir=False)
            passed = cmp_res["equivalent"] and (cmp_res["compilerA"]["ok"] == expect_ok)
            corpus_results.append(
                {
                    "name": name,
                    "expectOk": expect_ok,
                    "passed": passed,
                    "equivalent": cmp_res["equivalent"],
                    "irCount": cmp_res["compilerA"].get("irCount", 0),
                    "irHashA": cmp_res["compilerA"]["irHash"][:16],
                    "irHashB": cmp_res["compilerB"]["irHash"][:16],
                    "stageFailedA": cmp_res["compilerA"]["stageFailed"],
                    "stageFailedB": cmp_res["compilerB"]["stageFailed"],
                    "stepsB": cmp_res["compilerB"].get("steps", 0),
                    "durationMsA": cmp_res["compilerA"]["durationMs"],
                    "durationMsB": cmp_res["compilerB"]["durationMs"],
                    "firstDiff": cmp_res["firstDiff"],
                }
            )

        # 2. Self-hosting bootstrap across all 6 DPL compiler modules (Stage 0 -> 1 -> 2)
        module_results: List[Dict[str, Any]] = []
        total_selfhost_lines = 0
        total_selfhost_ir = 0

        for mod_name in SELFHOST_MODULES:
            mod_path = os.path.join(SELFHOST_DIR, mod_name)
            with open(mod_path, "r", encoding="utf-8") as fh:
                src = fh.read()
            line_count = len(src.splitlines())
            total_selfhost_lines += line_count

            stage0 = self.compile_with_a(src, mode="module")
            stage1 = self.compile_with_b(src, mode="module")
            stage2 = self.compile_with_b(src, mode="module")

            match_a_b1 = stage0["ok"] and stage1["ok"] and self.verify_fixpoint(stage0["irHash"], stage1["irHash"])
            deterministic = stage1["ok"] and stage2["ok"] and self.verify_fixpoint(stage1["irHash"], stage2["irHash"])
            fixpoint = match_a_b1 and deterministic
            diff = None if match_a_b1 else find_first_ir_diff(stage0["ir"], stage1["ir"])
            total_selfhost_ir += stage0.get("irCount", 0)

            module_results.append(
                {
                    "module": mod_name,
                    "lines": line_count,
                    "tokens": stage0["tokenCount"],
                    "irCount": stage0.get("irCount", 0),
                    "stage0Hash": stage0["irHash"][:16],
                    "stage1Hash": stage1["irHash"][:16],
                    "stage2Hash": stage2["irHash"][:16],
                    "stage0Ms": stage0["durationMs"],
                    "stage1Ms": stage1["durationMs"],
                    "stage2Ms": stage2["durationMs"],
                    "steps": stage1.get("steps", 0),
                    "matchAB": match_a_b1,
                    "deterministic": deterministic,
                    "fixpoint": fixpoint,
                    "firstDiff": diff,
                }
            )

        all_corpus_ok = all(r["passed"] for r in corpus_results)
        all_modules_ok = all(r["fixpoint"] for r in module_results)

        return {
            "ok": all_corpus_ok and all_modules_ok,
            "bootstrapStage": self.bootstrap_stage(),
            "referenceCompiler": "python-ref-0.1.0",
            "selfHostCompiler": "dpl-selfhost-0.1.0",
            "totalSelfHostLines": total_selfhost_lines,
            "totalSelfHostIR": total_selfhost_ir,
            "corpusPassed": sum(1 for r in corpus_results if r["passed"]),
            "corpusTotal": len(corpus_results),
            "modulesFixpoint": sum(1 for r in module_results if r["fixpoint"]),
            "modulesTotal": len(module_results),
            "durationMs": round((time.perf_counter() - started) * 1000, 2),
            "corpus": corpus_results,
            "modules": module_results,
        }


def list_selfhost_modules() -> Dict[str, Any]:
    items = []
    for mod_name in SELFHOST_MODULES:
        mod_path = os.path.join(SELFHOST_DIR, mod_name)
        with open(mod_path, "r", encoding="utf-8") as fh:
            src = fh.read()
        items.append(
            {
                "name": mod_name,
                "lines": len(src.splitlines()),
                "bytes": len(src.encode("utf-8")),
                "code": src,
            }
        )
    return {"ok": True, "modules": items}


def main() -> int:
    raw = sys.stdin.read(256_000).strip()
    payload = json.loads(raw) if raw else {"action": "verify"}
    action = payload.get("action", "verify")

    verifier = DPLBootstrapVerifier()
    if action == "modules":
        out = list_selfhost_modules()
    elif action == "compare":
        code = str(payload.get("code", ""))
        compile_mode = "module" if payload.get("compileMode") == "module" else "program"
        out = verifier.compare_source(code, mode=compile_mode, include_ir=True)
    else:
        out = verifier.run_full_bootstrap()

    sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
