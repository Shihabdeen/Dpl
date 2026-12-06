"""Isolated CLI entry point for compiling and executing DPL v0.1 source code.

Reads a JSON payload from stdin:
  { "code": "...", "inputs": ["..."], "includeArtifacts": true }

Writes a structured JSON response to stdout and never executes arbitrary host code.
"""

import json
import os
import sys
import time
from typing import Any, Dict, List

# Ensure parent directory of `dpl/` is importable even under `python3 -I`
_PACKAGE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PACKAGE_ROOT not in sys.path:
    sys.path.insert(0, _PACKAGE_ROOT)

from dpl.ai_stdlib import DPLAIClient, create_stdio_ai_handler  # noqa: E402
from dpl.db_stdlib import DatabaseManager  # noqa: E402
from dpl.errors import DPLError  # noqa: E402
from dpl.interpreter import Interpreter  # noqa: E402
from dpl.ir import IRGenerator  # noqa: E402
from dpl.lexer import Lexer  # noqa: E402
from dpl.parser import Parser  # noqa: E402
from dpl.sandbox import SandboxViolationError, apply_sandbox  # noqa: E402
from dpl.semantic import SemanticAnalyzer  # noqa: E402
from dpl.stdlib import (  # noqa: E402
    ALL_STDLIB_MODULES,
    HTTPHandler,
    StdlibRuntime,
    VALID_PERMISSIONS,
    VirtualFileSystem,
)
from dpl.android_backend import compile_to_android_project  # noqa: E402
from dpl.tokens import TokenType  # noqa: E402
from dpl.vm import DPLVirtualMachine, IRVerifier  # noqa: E402
from dpl.web_backend import compile_to_web_project  # noqa: E402

VALID_MODES = ("ast", "vm")
MAX_STDIN_BYTES = 131_072  # 128 KB max raw JSON request payload


def _apply_resource_limits() -> None:
    """Apply strict OS resource limits, scrub environment, and install audit hook."""
    apply_sandbox()


def compile_and_run(
    code: str,
    inputs: List[str] | None = None,
    include_artifacts: bool = True,
    mode: str = "ast",
    ai_client: DPLAIClient | None = None,
    permissions: List[str] | None = None,
    vfs_files: Dict[str, str] | None = None,
    http_handler: HTTPHandler | None = None,
    db_manager: DatabaseManager | None = None,
) -> Dict[str, Any]:
    started = time.perf_counter()
    if mode not in VALID_MODES:
        return {
            "ok": False,
            "engine": "python-dpl-0.1.0",
            "mode": mode,
            "durationMs": 0.0,
            "output": [],
            "errors": [
                {
                    "stage": "compiler",
                    "severity": "error",
                    "message": f"Invalid execution mode {mode!r}. Expected 'ast' or 'vm'.",
                    "line": 1,
                    "column": 1,
                }
            ],
            "warnings": [],
            "variables": [],
            "steps": 0,
            "appName": None,
            "version": None,
            "artifacts": {"tokens": [], "ast": None, "symbols": [], "ir": []},
        }

    engine_label = "python-dpl-vm-0.2.0" if mode == "vm" else "python-dpl-0.1.0"
    result: Dict[str, Any] = {
        "ok": False,
        "engine": engine_label,
        "mode": mode,
        "durationMs": 0.0,
        "output": [],
        "errors": [],
        "warnings": [],
        "variables": [],
        "steps": 0,
        "appName": None,
        "version": None,
        "artifacts": {
            "tokens": [],
            "ast": None,
            "symbols": [],
            "ir": [],
        },
    }

    try:
        # Stage 1: Lexer
        lexer = Lexer(code)
        tokens = lexer.tokenize()
        if include_artifacts:
            result["artifacts"]["tokens"] = [
                t.to_dict() for t in tokens if t.type not in (TokenType.NEWLINE, TokenType.EOF)
            ]

        # Stage 2: Parser
        parser = Parser(tokens)
        program = parser.parse()
        result["appName"] = program.app_name
        result["version"] = program.version
        if include_artifacts:
            result["artifacts"]["ast"] = program.to_dict()

        # Stage 3: Semantic Validation
        analyzer = SemanticAnalyzer()
        sem = analyzer.analyze(program)
        result["warnings"] = sem["warnings"]
        if include_artifacts:
            result["artifacts"]["symbols"] = sem["symbols"]

        if not sem["valid"]:
            result["errors"] = sem["errors"]
            result["durationMs"] = round((time.perf_counter() - started) * 1000, 2)
            return result

        # Stage 4: Intermediate Representation
        ir_gen = IRGenerator()
        ir_instructions = ir_gen.generate(program)
        if include_artifacts:
            result["artifacts"]["ir"] = [ins.to_dict() for ins in ir_instructions]

        # Stage 5: Execution (AST reference interpreter by default, or native IR VM)
        granted_perms = {p for p in (permissions or []) if p in VALID_PERMISSIONS}
        imported_mods = {imp.path for imp in program.imports if imp.path in ALL_STDLIB_MODULES}
        vfs = VirtualFileSystem(initial_files=vfs_files) if vfs_files else VirtualFileSystem()
        owned_db: DatabaseManager | None = None
        active_db = db_manager
        if active_db is None and "db" in granted_perms and "DB" in imported_mods:
            # Isolated ephemeral in-memory SQLite database (zero host disk/credential access)
            owned_db = DatabaseManager.with_memory_sqlite(alias="default")
            active_db = owned_db
        stdlib_rt = StdlibRuntime(
            imported_modules=imported_mods,
            permissions=granted_perms,
            vfs=vfs,
            http_handler=http_handler,
            db_manager=active_db,
        )
        try:
            if mode == "vm":
                verified_ir = IRVerifier().verify(ir_instructions)
                vm = DPLVirtualMachine(inputs=inputs or [], ai_client=ai_client, stdlib=stdlib_rt)
                exec_res = vm.run(verified_ir)
            else:
                interpreter = Interpreter(inputs=inputs or [], ai_client=ai_client, stdlib=stdlib_rt)
                exec_res = interpreter.run(program)
        finally:
            if owned_db is not None:
                owned_db.close_all()
        result["ok"] = True
        result["output"] = exec_res["output"]
        result["steps"] = exec_res["steps"]
        result["variables"] = exec_res["variables"]
    except DPLError as err:
        result["errors"].append(err.to_diagnostic().to_dict())
    except RecursionError:
        result["errors"].append(
            {
                "stage": "runtime",
                "severity": "error",
                "message": "Maximum recursion depth exceeded.",
                "line": 1,
                "column": 1,
            }
        )
    except SandboxViolationError as err:
        result["errors"].append(
            {
                "stage": "runtime",
                "severity": "error",
                "message": str(err),
                "line": 1,
                "column": 1,
            }
        )
    except MemoryError:
        result["errors"].append(
            {
                "stage": "runtime",
                "severity": "error",
                "message": "Memory limit exceeded inside sandbox.",
                "line": 1,
                "column": 1,
            }
        )
    except Exception:  # pragma: no cover - defensive guard without leaking internals
        result["errors"].append(
            {
                "stage": "compiler",
                "severity": "error",
                "message": "Internal compiler error during isolated execution.",
                "line": 1,
                "column": 1,
            }
        )

    result["durationMs"] = round((time.perf_counter() - started) * 1000, 2)
    return result


def main() -> int:
    ai_bridge = "--ai-bridge" in sys.argv[1:]
    compile_web = "--compile-web" in sys.argv[1:]
    compile_android = "--compile-android" in sys.argv[1:]
    _apply_resource_limits()
    if ai_bridge:
        raw_bytes = sys.stdin.buffer.readline(MAX_STDIN_BYTES + 1)
    else:
        raw_bytes = sys.stdin.buffer.read(MAX_STDIN_BYTES + 1)
    if len(raw_bytes) > MAX_STDIN_BYTES:
        sys.stdout.write(
            json.dumps(
                {
                    "ok": False,
                    "errors": [
                        {
                            "stage": "compiler",
                            "severity": "error",
                            "message": f"Execution request exceeds maximum size of {MAX_STDIN_BYTES // 1024} KB.",
                            "line": 1,
                            "column": 1,
                        }
                    ],
                }
            )
        )
        return 1
    raw = raw_bytes.decode("utf-8", errors="strict")
    if not raw.strip():
        sys.stdout.write(
            json.dumps(
                {
                    "ok": False,
                    "errors": [
                        {
                            "stage": "compiler",
                            "severity": "error",
                            "message": "Empty execution payload.",
                            "line": 1,
                            "column": 1,
                        }
                    ],
                }
            )
        )
        return 1

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        sys.stdout.write(
            json.dumps(
                {
                    "ok": False,
                    "errors": [
                        {
                            "stage": "compiler",
                            "severity": "error",
                            "message": "Malformed JSON execution request.",
                            "line": 1,
                            "column": 1,
                        }
                    ],
                }
            )
        )
        return 1

    if compile_web:
        code = payload.get("code", "")
        if not isinstance(code, str):
            sys.stdout.write(
                json.dumps(
                    {
                        "ok": False,
                        "errors": [
                            {
                                "stage": "compiler",
                                "severity": "error",
                                "message": "Invalid payload: 'code' must be a string.",
                                "line": 1,
                                "column": 1,
                            }
                        ],
                    }
                )
            )
            return 1
        source_filename = payload.get("sourceFileName", "main.dpl")
        mount_selector = payload.get("mountSelector", "#dpl-app")
        include_source_map = bool(payload.get("includeSourceMap", True))
        raw_default_inputs = payload.get("defaultInputs", [])
        default_inputs = (
            [str(x)[:4096] for x in raw_default_inputs[:200]]
            if isinstance(raw_default_inputs, list)
            else []
        )
        web_res = compile_to_web_project(
            code,
            source_filename=source_filename if isinstance(source_filename, str) else "main.dpl",
            mount_selector=mount_selector if isinstance(mount_selector, str) else "#dpl-app",
            include_source_map=include_source_map,
            default_inputs=default_inputs,
        )
        sys.stdout.write(json.dumps(web_res))
        sys.stdout.flush()
        return 0

    if compile_android:
        code = payload.get("code", "")
        if not isinstance(code, str):
            sys.stdout.write(
                json.dumps(
                    {
                        "ok": False,
                        "errors": [
                            {
                                "stage": "compiler",
                                "severity": "error",
                                "message": "Invalid payload: 'code' must be a string.",
                                "line": 1,
                                "column": 1,
                            }
                        ],
                    }
                )
            )
            return 1
        source_filename = payload.get("sourceFileName", "main.dpl")
        package_id = payload.get("packageId")
        raw_android_perms = payload.get("permissions", [])
        if not isinstance(raw_android_perms, list):
            raw_android_perms = []
        include_firebase = bool(payload.get("includeFirebase", False))
        min_sdk = payload.get("minSdk", 24)
        target_sdk = payload.get("targetSdk", 35)
        version_name = payload.get("versionName", "1.0.0")
        version_code = payload.get("versionCode", 1)
        raw_default_inputs = payload.get("defaultInputs", [])
        default_inputs = (
            [str(x)[:4096] for x in raw_default_inputs[:200]]
            if isinstance(raw_default_inputs, list)
            else []
        )
        android_res = compile_to_android_project(
            code,
            source_filename=source_filename if isinstance(source_filename, str) else "main.dpl",
            package_id=package_id if isinstance(package_id, str) else None,
            permissions=raw_android_perms,
            include_firebase=include_firebase,
            min_sdk=min_sdk if isinstance(min_sdk, int) and not isinstance(min_sdk, bool) else 24,
            target_sdk=target_sdk if isinstance(target_sdk, int) and not isinstance(target_sdk, bool) else 35,
            version_name=version_name if isinstance(version_name, str) else "1.0.0",
            version_code=version_code if isinstance(version_code, int) and not isinstance(version_code, bool) else 1,
            default_inputs=default_inputs,
        )
        sys.stdout.write(json.dumps(android_res))
        sys.stdout.flush()
        return 0

    code = payload.get("code", "")
    inputs = payload.get("inputs", [])
    include_artifacts = bool(payload.get("includeArtifacts", True))
    mode = payload.get("mode", "ast")

    if not isinstance(code, str) or not isinstance(inputs, list):
        sys.stdout.write(
            json.dumps(
                {
                    "ok": False,
                    "errors": [
                        {
                            "stage": "compiler",
                            "severity": "error",
                            "message": "Invalid payload fields: 'code' must be a string and 'inputs' a list.",
                            "line": 1,
                            "column": 1,
                        }
                    ],
                }
            )
        )
        return 1

    if not isinstance(mode, str) or mode not in VALID_MODES:
        sys.stdout.write(
            json.dumps(
                {
                    "ok": False,
                    "errors": [
                        {
                            "stage": "compiler",
                            "severity": "error",
                            "message": "Invalid execution mode: expected 'ast' or 'vm'.",
                            "line": 1,
                            "column": 1,
                        }
                    ],
                }
            )
        )
        return 1

    raw_perms = payload.get("permissions", [])
    if not isinstance(raw_perms, list) or any(not isinstance(p, str) or p not in VALID_PERMISSIONS for p in raw_perms):
        sys.stdout.write(
            json.dumps(
                {
                    "ok": False,
                    "errors": [
                        {
                            "stage": "compiler",
                            "severity": "error",
                            "message": "Invalid permissions list: allowed values are 'file', 'http', and 'db'.",
                            "line": 1,
                            "column": 1,
                        }
                    ],
                }
            )
        )
        return 1

    ai_client = DPLAIClient(handler=create_stdio_ai_handler()) if ai_bridge else None
    response = compile_and_run(
        code,
        [str(i) for i in inputs],
        include_artifacts=include_artifacts,
        mode=mode,
        ai_client=ai_client,
        permissions=list(raw_perms),
    )
    sys.stdout.write(json.dumps(response) + ("\n" if ai_bridge else ""))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
