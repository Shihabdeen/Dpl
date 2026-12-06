"""Concrete ES2022 Web Compiler Backend for Dolphin Language (DPL) — Phase 5.

Translates verified DPL Three-Address Intermediate Representation (IR) into a
standalone, runnable ES2022 web application project containing:
  - index.html            (strict Content Security Policy, no inline scripts/styles)
  - src/styles.css        (self-contained stylesheet, no external resources)
  - src/runtime.js        (sandboxed JS runtime compatibility layer & structured errors)
  - src/program.js        (translated ES2022 module lowered from verified DPL IR)
  - src/program.js.map    (Source Map v3 mapping generated JS lines to DPL source lines)
  - src/main.js           (safe DOM entry point using textContent/createElement only)
  - package.json          (Vite ES2022 build scripts + static server fallback)
  - vite.config.js        (ES2022 target + sourcemap configuration)
  - README.md             (usage instructions, browser security posture, support matrix)

Security guarantees:
  - Never executes generated JavaScript on the host server.
  - Serializes all string/const literals with strict JSON + HTML/script-breakout escaping.
  - Stores DPL variables and user functions inside ES2022 Map instances and DPL maps
    inside null-prototype objects (Object.create(null)) to prevent prototype pollution.
  - Uses deterministic synthetic JS function names (fn_0, fn_1, ...) instead of splicing
    raw user identifiers into JS syntax.
  - Escapes all HTML interpolations with html.escape(..., quote=True).
  - Emits strict CSP meta headers with script-src 'self', style-src 'self', connect-src 'none'.
  - Explicitly rejects unsupported or privileged server-only modules (AI, FILE, HTTP, etc.)
    rather than emitting unsafe stubs or claiming full language support prematurely.
"""

from __future__ import annotations

from dataclasses import dataclass
import html
import json
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .errors import DPLError, IRVerificationError
from .extensions import BuildArtifact, WebBackend
from .interpreter import (
    MAX_CALL_DEPTH,
    MAX_COLLECTION_ITEMS,
    MAX_LOOP_ITERATIONS,
    MAX_OUTPUT_LINES,
    MAX_STRING_LEN,
    MAX_TOTAL_OUTPUT_CHARS,
)
from .ir import IRGenerator, IRInstruction
from .lexer import Lexer
from .parser import Parser
from .semantic import SemanticAnalyzer
from .vm import (
    DEFAULT_VM_MAX_STEPS,
    IROpcode,
    IRVerifier,
    OperandKind,
    TypedInstruction,
    TypedOperand,
    VerifiedIRProgram,
    VMFunction,
)

WEB_BACKEND_VERSION = "0.5.0"

SUPPORTED_BUILTINS: Set[str] = {
    "LEN",
    "PUSH",
    "POP",
    "KEYS",
    "HAS",
    "CHAR_AT",
    "SUBSTR",
    "STR_FIND",
    "JOIN",
    "SPLIT",
    "IS_ALPHA",
    "IS_DIGIT",
    "IS_ALNUM",
    "ORD",
    "CHR",
    "JSON_STR",
    "TO_NUM",
    "TO_STR",
    "TYPE",
    "ABS",
    "ROUND",
}

SUPPORTED_STDLIB_MODULES: Dict[str, Set[str]] = {
    "STRING": {
        "UPPER",
        "LOWER",
        "TRIM",
        "CONTAINS",
        "STARTS_WITH",
        "ENDS_WITH",
        "REPLACE",
        "SPLIT",
        "JOIN",
        "SUBSTR",
        "LEN",
        "REPEAT",
        "REVERSE",
        "INDEX_OF",
    },
    "NUMBER": {
        "PARSE",
        "IS_INT",
        "IS_FLOAT",
        "IS_EVEN",
        "IS_ODD",
        "IS_FINITE",
        "CLAMP",
        "TO_INT",
        "TO_FLOAT",
        "TO_FIXED",
    },
    "BOOLEAN": {
        "PARSE",
        "TO_BOOL",
        "AND",
        "OR",
        "NOT",
        "XOR",
        "TO_INT",
    },
    "MATH": {
        "PI",
        "E",
        "ABS",
        "MIN",
        "MAX",
        "FLOOR",
        "CEIL",
        "ROUND",
        "SQRT",
        "POW",
        "SIN",
        "COS",
        "TAN",
        "LOG",
        "SIGN",
        "GCD",
    },
}

PRIVILEGED_SERVER_ONLY_MODULES: Set[str] = {"AI", "FILE", "HTTP", "DB"}

_MOUNT_SELECTOR_RE = re.compile(r"^#[A-Za-z_][A-Za-z0-9_-]{0,63}$")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]")
_SLUG_RE = re.compile(r"[^a-z0-9-]+")
_VLQ_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


class WebCompileError(DPLError):
    """Raised when a DPL program uses features unsupported by the ES2022 web backend."""

    stage = "compiler"


def _js_literal(value: Any) -> str:
    """Serialize a Python primitive into a safe ES2022 literal.

    Escapes `<`, `>`, `/`, U+2028, and U+2029 so literals cannot break out of
    JS strings or HTML `<script>` contexts.
    """
    raw = json.dumps(value, ensure_ascii=True)
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("/", "\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _safe_filename(name: Optional[str]) -> str:
    base = (name or "main.dpl").replace("\\", "/").split("/")[-1].strip()
    cleaned = _SAFE_FILENAME_RE.sub("_", base)
    if not cleaned or cleaned in (".", ".."):
        return "main.dpl"
    if not cleaned.endswith(".dpl"):
        cleaned = f"{cleaned}.dpl"
    return cleaned[:80]


def _safe_package_slug(app_name: str) -> str:
    slug = _SLUG_RE.sub("-", app_name.lower().strip()).strip("-")
    if not slug or not slug[0].isalpha():
        slug = f"dpl-{slug}" if slug else "dpl-web-app"
    return slug[:64]


def _safe_mount_selector(selector: Optional[str]) -> str:
    if isinstance(selector, str) and _MOUNT_SELECTOR_RE.match(selector):
        return selector
    return "#dpl-app"


def _encode_vlq(value: int) -> str:
    """Encode a signed integer using Base64 VLQ for Source Map v3."""
    vlq = (-value << 1) | 1 if value < 0 else (value << 1)
    out: List[str] = []
    while True:
        digit = vlq & 0x1F
        vlq >>= 5
        if vlq > 0:
            digit |= 0x20
        out.append(_VLQ_CHARS[digit])
        if vlq == 0:
            break
    return "".join(out)


def _build_source_map_v3(
    generated_file: str,
    source_file: str,
    line_mappings: Sequence[Optional[int]],
    source_content: Optional[str] = None,
) -> str:
    """Build a valid Source Map v3 JSON mapping generated JS lines to 1-based DPL lines."""
    prev_source_line = 0
    groups: List[str] = []
    for dpl_line in line_mappings:
        if dpl_line is None or dpl_line < 1:
            groups.append("")
            continue
        target_line = dpl_line - 1  # 0-based source line
        # Segment: [genCol=0, sourceIdx=0, srcLineDelta, srcCol=0]
        seg = (
            _encode_vlq(0)
            + _encode_vlq(0)
            + _encode_vlq(target_line - prev_source_line)
            + _encode_vlq(0)
        )
        prev_source_line = target_line
        groups.append(seg)

    payload: Dict[str, Any] = {
        "version": 3,
        "file": generated_file,
        "sourceRoot": "",
        "sources": [source_file],
        "names": [],
        "mappings": ";".join(groups),
    }
    if source_content is not None:
        payload["sourcesContent"] = [source_content]
    return json.dumps(payload, indent=2) + "\n"


@dataclass
class _JSEmitter:
    """Accumulates generated ES2022 source lines and parallel DPL line numbers."""

    lines: List[str]
    src_lines: List[Optional[int]]

    def __init__(self) -> None:
        self.lines = []
        self.src_lines = []

    def emit(self, text: str = "", dpl_line: Optional[int] = None) -> None:
        self.lines.append(text)
        self.src_lines.append(dpl_line)

    def render(self) -> str:
        return "\n".join(self.lines) + "\n"


class ES2022WebBackend(WebBackend):
    """Concrete WebBackend compiling verified DPL IR into an ES2022 web project."""

    target_name = "web-es2022"
    status = "implemented"

    def __init__(
        self,
        *,
        source_filename: str = "main.dpl",
        source_code: Optional[str] = None,
        mount_selector: str = "#dpl-app",
        include_source_map: bool = True,
        imported_modules: Optional[Sequence[str]] = None,
        default_inputs: Optional[Sequence[str]] = None,
    ) -> None:
        self.source_filename = _safe_filename(source_filename)
        self.source_code = source_code
        self.mount_selector = _safe_mount_selector(mount_selector)
        self.include_source_map = include_source_map
        self.imported_modules = sorted(set(imported_modules or ()))
        self.default_inputs = [str(x) for x in (default_inputs or ())]

    def emit(self, app_name: str, instructions: Sequence[IRInstruction]) -> List[BuildArtifact]:
        """Verify and lower DPL IR instructions into a complete ES2022 web project."""
        verified = IRVerifier().verify(instructions)
        resolved_app = (app_name or verified.app_name or "DolphinApp").strip() or "DolphinApp"
        return self.emit_verified(resolved_app, verified)

    def emit_verified(self, app_name: str, program: VerifiedIRProgram) -> List[BuildArtifact]:
        """Lower an already-verified DPL IR program into runnable web project artifacts."""
        self._validate_supported_imports_and_calls(program)

        program_js, program_map = self._emit_program_module(app_name, program)
        runtime_js = self._emit_runtime_module()
        main_js = self.emit_bundle_entry(app_name, self.mount_selector)
        index_html = self._emit_index_html(app_name, self.mount_selector)
        styles_css = self._emit_styles_css()
        package_json = self._emit_package_json(app_name)
        vite_config = self._emit_vite_config()
        readme_md = self._emit_readme(app_name, program)

        artifacts: List[BuildArtifact] = [
            BuildArtifact(path="index.html", content=index_html, target=self.target_name),
            BuildArtifact(path="package.json", content=package_json, target=self.target_name),
            BuildArtifact(path="vite.config.js", content=vite_config, target=self.target_name),
            BuildArtifact(path="README.md", content=readme_md, target=self.target_name),
            BuildArtifact(path="src/styles.css", content=styles_css, target=self.target_name),
            BuildArtifact(path="src/runtime.js", content=runtime_js, target=self.target_name),
            BuildArtifact(path="src/program.js", content=program_js, target=self.target_name),
        ]
        if self.include_source_map and program_map is not None:
            artifacts.append(
                BuildArtifact(path="src/program.js.map", content=program_map, target=self.target_name)
            )
        artifacts.append(
            BuildArtifact(path="src/main.js", content=main_js, target=self.target_name)
        )
        return artifacts

    def _validate_supported_imports_and_calls(self, program: VerifiedIRProgram) -> None:
        for mod in self.imported_modules:
            if mod in PRIVILEGED_SERVER_ONLY_MODULES:
                raise WebCompileError(
                    f"Module '{mod}' requires a restricted server-side capability and cannot be compiled into a standalone static web bundle.",
                    line=1,
                    column=1,
                    hint="Remove this import or keep it on the server execution backend until a browser proxy adapter is configured.",
                )
            if mod not in SUPPORTED_STDLIB_MODULES:
                supported = ", ".join(sorted(SUPPORTED_STDLIB_MODULES))
                raise WebCompileError(
                    f"Standard library module '{mod}' is not yet supported by the web-es2022 backend (supported: {supported}).",
                    line=1,
                    column=1,
                )

        for ins in program.instructions:
            if ins.op != IROpcode.CALL:
                continue
            callee = str(ins.args[0].value)
            if "." in callee:
                mod, fn_name = callee.split(".", 1)
                if mod in PRIVILEGED_SERVER_ONLY_MODULES:
                    raise WebCompileError(
                        f"Call '{callee}()' requires a restricted server-side capability and is not supported in standalone web exports.",
                        line=ins.line,
                        column=1,
                    )
                if mod not in SUPPORTED_STDLIB_MODULES:
                    supported = ", ".join(sorted(SUPPORTED_STDLIB_MODULES))
                    raise WebCompileError(
                        f"Call '{callee}()' uses module '{mod}', which is not yet implemented in the web-es2022 runtime (supported: {supported}).",
                        line=ins.line,
                        column=1,
                    )
                if fn_name not in SUPPORTED_STDLIB_MODULES[mod]:
                    raise WebCompileError(
                        f"Function '{callee}()' is not implemented in the web-es2022 runtime.",
                        line=ins.line,
                        column=1,
                    )

    # ------------------------------------------------------------------
    # IR -> ES2022 JavaScript translation
    # ------------------------------------------------------------------

    def _emit_program_module(
        self,
        app_name: str,
        program: VerifiedIRProgram,
    ) -> Tuple[str, Optional[str]]:
        em = _JSEmitter()
        em.emit("// Generated by Dolphin Language (DPL) Web Compiler — target: web-es2022")
        em.emit("// Do not edit directly; re-export from DPL source.")
        em.emit(f"// Source: {self.source_filename}")
        em.emit("import { DPLRuntime, DPLRuntimeError, createClosure, createFrame } from './runtime.js';")
        em.emit("")

        uses_input = any(ins.op == IROpcode.INPUT for ins in program.instructions)
        used_modules = sorted(
            {
                str(ins.args[0].value).split(".", 1)[0]
                for ins in program.instructions
                if ins.op == IROpcode.CALL and "." in str(ins.args[0].value)
            }
            | set(self.imported_modules)
        )
        meta = {
            "appName": app_name,
            "version": program.version or "1.0",
            "target": self.target_name,
            "compilerVersion": WEB_BACKEND_VERSION,
            "sourceFile": self.source_filename,
            "usesInput": uses_input,
            "importedModules": used_modules,
            "defaultInputs": self.default_inputs,
            "irInstructionCount": len(program.instructions),
        }
        em.emit(f"export const APP_META = Object.freeze({_js_literal(meta)});")
        em.emit("")

        # Deterministic synthetic JS function identifiers for all functions (top-level + nested)
        ordered_funcs: List[VMFunction] = sorted(
            program.func_by_begin_ip.values(), key=lambda f: f.entry_ip
        )
        fn_js_names: Dict[int, str] = {
            fn.entry_ip - 1: f"dpl_fn_{idx}" for idx, fn in enumerate(ordered_funcs)
        }

        for fn in ordered_funcs:
            begin_ip = fn.entry_ip - 1
            js_name = fn_js_names[begin_ip]
            self._emit_ir_region(
                em=em,
                js_fn_name=js_name,
                dpl_name=fn.name,
                start_ip=fn.entry_ip,
                end_ip=fn.end_ip,
                is_function=True,
                program=program,
                fn_js_names=fn_js_names,
            )
            em.emit("")

        # Emit START body region (from start_ip to end of instructions)
        self._emit_ir_region(
            em=em,
            js_fn_name="dpl_start",
            dpl_name="START",
            start_ip=program.start_ip,
            end_ip=len(program.instructions),
            is_function=False,
            program=program,
            fn_js_names=fn_js_names,
        )
        em.emit("")

        # Top-level runner function
        em.emit("export async function runProgram(options = {}) {")
        em.emit("  const rt = options instanceof DPLRuntime ? options : new DPLRuntime(options);")
        em.emit("  const rootFrame = createFrame('START', null);")
        for fn in ordered_funcs:
            if fn.top_level:
                begin_ip = fn.entry_ip - 1
                js_name = fn_js_names[begin_ip]
                params_lit = _js_literal(list(fn.params))
                em.emit(
                    f"  rootFrame.locals.set({_js_literal(fn.name)}, createClosure({_js_literal(fn.name)}, {params_lit}, {js_name}, rootFrame));",
                    dpl_line=fn.line,
                )
        em.emit("  await dpl_start(rt, rootFrame);")
        em.emit("  return rt.snapshot(APP_META, rootFrame);")
        em.emit("}")
        em.emit("")
        em.emit("export { DPLRuntime, DPLRuntimeError };")
        if self.include_source_map:
            em.emit("//# sourceMappingURL=program.js.map")

        js_code = em.render()
        source_map = (
            _build_source_map_v3(
                generated_file="program.js",
                source_file=self.source_filename,
                line_mappings=em.src_lines,
                source_content=self.source_code,
            )
            if self.include_source_map
            else None
        )
        return js_code, source_map

    def _collect_region_ips(
        self,
        start_ip: int,
        end_ip: int,
        program: VerifiedIRProgram,
    ) -> List[int]:
        """Collect instruction IPs belonging to this region, skipping nested FUNC bodies."""
        ips: List[int] = []
        ip = start_ip
        while ip < end_ip:
            ins = program.instructions[ip]
            if ins.op == IROpcode.FUNC_BEGIN:
                nested = program.func_by_begin_ip[ip]
                ip = nested.end_ip + 1
                continue
            ips.append(ip)
            ip += 1
        return ips

    def _emit_ir_region(
        self,
        *,
        em: _JSEmitter,
        js_fn_name: str,
        dpl_name: str,
        start_ip: int,
        end_ip: int,
        is_function: bool,
        program: VerifiedIRProgram,
        fn_js_names: Dict[int, str],
    ) -> None:
        region_ips = self._collect_region_ips(start_ip, end_ip, program)
        comment_name = _js_literal(dpl_name)
        em.emit(f"async function {js_fn_name}(rt, frame) {{ // {comment_name}")
        if not region_ips:
            em.emit("  return null;")
            em.emit("}")
            return

        # Partition region into basic blocks starting at: first ip, any LABEL,
        # any jump target (including continue_redirects), or immediately after a JMP/JMP_IF_FALSE/RET/HALT.
        region_set = set(region_ips)
        block_starts: Set[int] = {region_ips[0]}
        for idx, ip in enumerate(region_ips):
            ins = program.instructions[ip]
            if ins.op == IROpcode.LABEL:
                block_starts.add(ip)
            elif ins.op == IROpcode.JMP:
                lbl_name = ins.args[0].value
                redirect = program.continue_redirects.get(ip)
                target_ip = redirect if redirect is not None else program.labels[lbl_name]
                if target_ip in region_set:
                    block_starts.add(target_ip)
                if idx + 1 < len(region_ips):
                    block_starts.add(region_ips[idx + 1])
            elif ins.op == IROpcode.JMP_IF_FALSE:
                target_ip = program.labels[ins.args[1].value]
                if target_ip in region_set:
                    block_starts.add(target_ip)
                if idx + 1 < len(region_ips):
                    block_starts.add(region_ips[idx + 1])
            elif ins.op in (IROpcode.RET, IROpcode.HALT):
                if idx + 1 < len(region_ips):
                    block_starts.add(region_ips[idx + 1])

        ordered_starts = sorted(block_starts)
        blocks: List[Tuple[int, List[int]]] = []
        current_start = ordered_starts[0]
        current_ips: List[int] = []
        for ip in region_ips:
            if ip in block_starts and current_ips:
                blocks.append((current_start, current_ips))
                current_start = ip
                current_ips = [ip]
            else:
                current_ips.append(ip)
        if current_ips:
            blocks.append((current_start, current_ips))

        em.emit(f"  let pc = {region_ips[0]};")
        em.emit("  let prevPc = -1;")
        em.emit("  while (true) {")
        em.emit("    switch (pc) {")

        for b_idx, (b_start, b_ips) in enumerate(blocks):
            next_block_ip = blocks[b_idx + 1][0] if b_idx + 1 < len(blocks) else -1
            em.emit(f"      case {b_start}: {{")
            terminated = False
            for ip in b_ips:
                ins = program.instructions[ip]
                em.emit(f"        rt.step({ins.line});", dpl_line=ins.line)
                terminated = self._emit_instruction(
                    em=em,
                    ip=ip,
                    ins=ins,
                    is_function=is_function,
                    program=program,
                    fn_js_names=fn_js_names,
                )
                if terminated:
                    break
                em.emit(f"        prevPc = {ip};")
            if not terminated:
                if next_block_ip >= 0:
                    em.emit(f"        pc = {next_block_ip};")
                    em.emit("        break;")
                else:
                    em.emit("        return null;")
            em.emit("      }")

        em.emit("      default:")
        em.emit(
            "        throw new DPLRuntimeError('Invalid control-flow block target in compiled IR.', 1, 1, 'INTERNAL_PC');"
        )
        em.emit("    }")
        em.emit("  }")
        em.emit("}")

    def _operand_expr(self, op: TypedOperand, line: int) -> str:
        if op.kind == OperandKind.TEMP:
            return f"rt.readTemp(frame, {_js_literal(op.value)}, {line})"
        if op.kind == OperandKind.VAR:
            return f"rt.getVar(frame, {_js_literal(op.value)}, {line})"
        if op.kind == OperandKind.CONST:
            return _js_literal(op.value)
        if op.kind == OperandKind.NULL:
            return "null"
        raise WebCompileError(f"Unsupported IR operand kind '{op.kind.value}'.", line=line, column=1)

    def _write_target_stmt(self, target: Optional[TypedOperand], expr: str, line: int) -> str:
        if target is None:
            return f"{expr};"
        if target.kind == OperandKind.TEMP:
            return f"frame.temps.set({_js_literal(target.value)}, {expr});"
        if target.kind == OperandKind.VAR:
            return f"rt.setVar(frame, {_js_literal(target.value)}, {expr}, {line});"
        raise WebCompileError(f"Unsupported IR target kind '{target.kind.value}'.", line=line, column=1)

    def _emit_instruction(
        self,
        *,
        em: _JSEmitter,
        ip: int,
        ins: TypedInstruction,
        is_function: bool,
        program: VerifiedIRProgram,
        fn_js_names: Dict[int, str],
    ) -> bool:
        """Emit JS statements for one IR instruction. Returns True if block terminates."""
        op = ins.op
        ln = ins.line

        if op in (IROpcode.HEADER, IROpcode.APP):
            return False

        if op == IROpcode.LABEL:
            rep_meta = program.repeat_loops.get(ip)
            rng_meta = program.range_loops_by_header.get(ip)
            restore_vars = program.range_loops_by_end.get(ip)
            em.emit(f"        if (prevPc < {ip}) {{", dpl_line=ln)
            em.emit(f"          frame.loopCounts.delete({ip});")
            if rep_meta is not None:
                lim_expr = self._operand_expr(rep_meta.limit_operand, rep_meta.line)
                em.emit(f"          rt.validateRepeatCount({lim_expr}, {rep_meta.line});", dpl_line=rep_meta.line)
            if rng_meta is not None:
                end_expr = self._operand_expr(rng_meta.end_operand, rng_meta.line)
                em.emit(
                    f"          rt.validateRangeBounds(frame, {_js_literal(rng_meta.var_name)}, {end_expr}, {rng_meta.line});",
                    dpl_line=rng_meta.line,
                )
            em.emit("        }")
            if restore_vars:
                for vname in restore_vars:
                    em.emit(f"        rt.restoreRangeVar(frame, {_js_literal(vname)});", dpl_line=ln)
            return False

        if op == IROpcode.HALT:
            em.emit("        return null;", dpl_line=ln)
            return True

        if op == IROpcode.JMP:
            lbl_name = str(ins.args[0].value)
            if lbl_name.startswith("L_SKIPFUNC_") and (ip + 1) in program.func_by_begin_ip:
                nested_fn = program.func_by_begin_ip[ip + 1]
                nested_js = fn_js_names[ip + 1]
                params_lit = _js_literal(list(nested_fn.params))
                em.emit(
                    f"        frame.locals.set({_js_literal(nested_fn.name)}, createClosure({_js_literal(nested_fn.name)}, {params_lit}, {nested_js}, frame));",
                    dpl_line=nested_fn.line,
                )
            redirect = program.continue_redirects.get(ip)
            target_ip = redirect if redirect is not None else program.labels[lbl_name]
            if target_ip <= ip:
                em.emit(f"        rt.checkLoopBackedge(frame, {target_ip}, {ln});", dpl_line=ln)
            em.emit(f"        prevPc = {ip};", dpl_line=ln)
            em.emit(f"        pc = {target_ip};", dpl_line=ln)
            em.emit("        break;")
            return True

        if op == IROpcode.JMP_IF_FALSE:
            cond_expr = self._operand_expr(ins.args[0], ln)
            target_ip = program.labels[str(ins.args[1].value)]
            em.emit(f"        if (!rt.isTruthy({cond_expr})) {{", dpl_line=ln)
            if target_ip <= ip:
                em.emit(f"          rt.checkLoopBackedge(frame, {target_ip}, {ln});", dpl_line=ln)
            em.emit(f"          prevPc = {ip};")
            em.emit(f"          pc = {target_ip};")
            em.emit("          break;")
            em.emit("        }")
            return False

        if op == IROpcode.LOAD_CONST:
            val_expr = _js_literal(ins.args[0].value)
            em.emit(f"        {self._write_target_stmt(ins.target, val_expr, ln)}", dpl_line=ln)
            return False

        if op == IROpcode.LOAD:
            vname = _js_literal(ins.args[0].value)
            em.emit(
                f"        {self._write_target_stmt(ins.target, f'rt.getVar(frame, {vname}, {ln})', ln)}",
                dpl_line=ln,
            )
            return False

        if op == IROpcode.DECL_STORE:
            assert ins.target is not None
            vname = _js_literal(ins.target.value)
            if ip in program.range_loops_by_decl:
                em.emit(f"        rt.saveRangeVar(frame, {vname});", dpl_line=ln)
            val_expr = self._operand_expr(ins.args[0], ln)
            em.emit(f"        frame.locals.set({vname}, {val_expr});", dpl_line=ln)
            return False

        if op == IROpcode.STORE:
            assert ins.target is not None
            vname = _js_literal(ins.target.value)
            val_expr = self._operand_expr(ins.args[0], ln)
            em.emit(f"        rt.setVar(frame, {vname}, {val_expr}, {ln});", dpl_line=ln)
            return False

        if op == IROpcode.ADD:
            l_e = self._operand_expr(ins.args[0], ln)
            r_e = self._operand_expr(ins.args[1], ln)
            em.emit(f"        {self._write_target_stmt(ins.target, f'rt.add({l_e}, {r_e}, {ln})', ln)}", dpl_line=ln)
            return False

        if op == IROpcode.SUB:
            l_e = self._operand_expr(ins.args[0], ln)
            r_e = self._operand_expr(ins.args[1], ln)
            em.emit(f"        {self._write_target_stmt(ins.target, f'rt.sub({l_e}, {r_e}, {ln})', ln)}", dpl_line=ln)
            return False

        if op == IROpcode.MUL:
            l_e = self._operand_expr(ins.args[0], ln)
            r_e = self._operand_expr(ins.args[1], ln)
            em.emit(f"        {self._write_target_stmt(ins.target, f'rt.mul({l_e}, {r_e}, {ln})', ln)}", dpl_line=ln)
            return False

        if op == IROpcode.DIV:
            l_e = self._operand_expr(ins.args[0], ln)
            r_e = self._operand_expr(ins.args[1], ln)
            em.emit(f"        {self._write_target_stmt(ins.target, f'rt.div({l_e}, {r_e}, {ln})', ln)}", dpl_line=ln)
            return False

        if op == IROpcode.MOD:
            l_e = self._operand_expr(ins.args[0], ln)
            r_e = self._operand_expr(ins.args[1], ln)
            em.emit(f"        {self._write_target_stmt(ins.target, f'rt.mod({l_e}, {r_e}, {ln})', ln)}", dpl_line=ln)
            return False

        if op == IROpcode.CMP_EQ:
            l_e = self._operand_expr(ins.args[0], ln)
            r_e = self._operand_expr(ins.args[1], ln)
            em.emit(f"        {self._write_target_stmt(ins.target, f'rt.eq({l_e}, {r_e})', ln)}", dpl_line=ln)
            return False

        if op == IROpcode.CMP_NE:
            l_e = self._operand_expr(ins.args[0], ln)
            r_e = self._operand_expr(ins.args[1], ln)
            em.emit(f"        {self._write_target_stmt(ins.target, f'!rt.eq({l_e}, {r_e})', ln)}", dpl_line=ln)
            return False

        if op in (IROpcode.CMP_LT, IROpcode.CMP_LE, IROpcode.CMP_GT, IROpcode.CMP_GE):
            sym = {
                IROpcode.CMP_LT: "<",
                IROpcode.CMP_LE: "<=",
                IROpcode.CMP_GT: ">",
                IROpcode.CMP_GE: ">=",
            }[op]
            l_e = self._operand_expr(ins.args[0], ln)
            r_e = self._operand_expr(ins.args[1], ln)
            em.emit(
                f"        {self._write_target_stmt(ins.target, f'rt.cmp({_js_literal(sym)}, {l_e}, {r_e}, {ln})', ln)}",
                dpl_line=ln,
            )
            return False

        if op == IROpcode.LOGIC_AND:
            l_e = self._operand_expr(ins.args[0], ln)
            r_e = self._operand_expr(ins.args[1], ln)
            em.emit(
                f"        {self._write_target_stmt(ins.target, f'(rt.isTruthy({l_e}) && rt.isTruthy({r_e}))', ln)}",
                dpl_line=ln,
            )
            return False

        if op == IROpcode.LOGIC_OR:
            l_e = self._operand_expr(ins.args[0], ln)
            r_e = self._operand_expr(ins.args[1], ln)
            em.emit(
                f"        {self._write_target_stmt(ins.target, f'(rt.isTruthy({l_e}) || rt.isTruthy({r_e}))', ln)}",
                dpl_line=ln,
            )
            return False

        if op == IROpcode.UNOP_NEG:
            v_e = self._operand_expr(ins.args[0], ln)
            em.emit(f"        {self._write_target_stmt(ins.target, f'rt.neg({v_e}, {ln})', ln)}", dpl_line=ln)
            return False

        if op == IROpcode.UNOP_NOT:
            v_e = self._operand_expr(ins.args[0], ln)
            em.emit(f"        {self._write_target_stmt(ins.target, f'!rt.isTruthy({v_e})', ln)}", dpl_line=ln)
            return False

        if op == IROpcode.LIST_NEW:
            items = ", ".join(self._operand_expr(a, ln) for a in ins.args)
            em.emit(
                f"        {self._write_target_stmt(ins.target, f'rt.makeList([{items}], {ln})', ln)}",
                dpl_line=ln,
            )
            return False

        if op == IROpcode.MAP_NEW:
            pairs = ", ".join(self._operand_expr(a, ln) for a in ins.args)
            em.emit(
                f"        {self._write_target_stmt(ins.target, f'rt.makeMap([{pairs}], {ln})', ln)}",
                dpl_line=ln,
            )
            return False

        if op == IROpcode.INDEX_GET:
            t_e = self._operand_expr(ins.args[0], ln)
            i_e = self._operand_expr(ins.args[1], ln)
            em.emit(
                f"        {self._write_target_stmt(ins.target, f'rt.indexGet({t_e}, {i_e}, {ln})', ln)}",
                dpl_line=ln,
            )
            return False

        if op == IROpcode.INDEX_SET:
            t_e = self._operand_expr(ins.args[0], ln)
            i_e = self._operand_expr(ins.args[1], ln)
            v_e = self._operand_expr(ins.args[2], ln)
            em.emit(f"        rt.indexSet({t_e}, {i_e}, {v_e}, {ln});", dpl_line=ln)
            return False

        if op == IROpcode.PRINT:
            args_js = ", ".join(self._operand_expr(a, ln) for a in ins.args)
            em.emit(f"        rt.print([{args_js}], {ln});", dpl_line=ln)
            return False

        if op == IROpcode.INPUT:
            prompt_op = ins.args[0]
            prompt_js = "null" if prompt_op.kind == OperandKind.NULL else self._operand_expr(prompt_op, ln)
            assert ins.target is not None
            if ins.target.kind == OperandKind.VAR:
                vname = _js_literal(ins.target.value)
                em.emit(f"        frame.locals.set({vname}, await rt.readInput({prompt_js}, {ln}));", dpl_line=ln)
            else:
                tname = _js_literal(ins.target.value)
                em.emit(f"        frame.temps.set({tname}, await rt.readInput({prompt_js}, {ln}));", dpl_line=ln)
            return False

        if op == IROpcode.CALL:
            callee_lit = _js_literal(str(ins.args[0].value))
            args_js = ", ".join(self._operand_expr(a, ln) for a in ins.args[1:])
            call_expr = f"await rt.call(frame, {callee_lit}, [{args_js}], {ln})"
            em.emit(f"        {self._write_target_stmt(ins.target, call_expr, ln)}", dpl_line=ln)
            return False

        if op == IROpcode.RET:
            if not is_function:
                em.emit(
                    f"        throw new DPLRuntimeError('RETURN executed outside of a function.', {ln}, 1, 'INVALID_RETURN');",
                    dpl_line=ln,
                )
                return True
            ret_expr = self._operand_expr(ins.args[0], ln)
            em.emit(f"        return {ret_expr};", dpl_line=ln)
            return True

        raise WebCompileError(f"Unsupported IR opcode '{op.value}'.", line=ln, column=1)

    # ------------------------------------------------------------------
    # Browser Entry Point (`WebBackend` abstract method contract)
    # ------------------------------------------------------------------

    def emit_bundle_entry(self, app_name: str, mount_selector: str) -> str:
        """Generate the safe browser entry script binding DPL output to a DOM node."""
        safe_sel = _safe_mount_selector(mount_selector)
        safe_app_lit = _js_literal(app_name)
        safe_sel_lit = _js_literal(safe_sel)
        return f"""// Dolphin Language (DPL) Browser Entry Script — target: web-es2022
// Renders output exclusively via textContent and createElement (no raw HTML injection).
import {{ APP_META, DPLRuntimeError, runProgram }} from './program.js';

const APP_NAME = {safe_app_lit};
const MOUNT_SELECTOR = {safe_sel_lit};

function el(tag, className, text) {{
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}}

function clearNode(node) {{
  while (node.firstChild) {{
    node.removeChild(node.firstChild);
  }}
}}

function mount() {{
  const root = document.querySelector(MOUNT_SELECTOR);
  if (!root) return;
  clearNode(root);

  const shell = el('div', 'dpl-shell');

  const header = el('header', 'dpl-header');
  const titleGroup = el('div', 'dpl-title-group');
  titleGroup.appendChild(el('h1', 'dpl-title', APP_NAME));
  titleGroup.appendChild(
    el('span', 'dpl-meta', `DPL ${{APP_META.version}} · web-es2022 · ${{APP_META.sourceFile}}`)
  );
  header.appendChild(titleGroup);

  const actions = el('div', 'dpl-actions');
  const runBtn = el('button', 'dpl-btn dpl-btn-primary', 'Run');
  runBtn.type = 'button';
  const clearBtn = el('button', 'dpl-btn dpl-btn-secondary', 'Clear');
  clearBtn.type = 'button';
  actions.appendChild(runBtn);
  actions.appendChild(clearBtn);
  header.appendChild(actions);
  shell.appendChild(header);

  let inputArea = null;
  if (APP_META.usesInput) {{
    const inputSection = el('section', 'dpl-panel');
    const label = el('label', 'dpl-label', 'Program Input (one line per INPUT)');
    label.setAttribute('for', 'dpl-stdin-input');
    inputArea = el('textarea', 'dpl-textarea');
    inputArea.id = 'dpl-stdin-input';
    inputArea.rows = 3;
    inputArea.placeholder = 'Enter one line per INPUT statement...';
    if (Array.isArray(APP_META.defaultInputs) && APP_META.defaultInputs.length > 0) {{
      inputArea.value = APP_META.defaultInputs.join('\\n');
    }}
    inputSection.appendChild(label);
    inputSection.appendChild(inputArea);
    shell.appendChild(inputSection);
  }}

  const statusBar = el('div', 'dpl-status', 'Ready');
  shell.appendChild(statusBar);

  const outSection = el('section', 'dpl-panel');
  outSection.appendChild(el('h2', 'dpl-section-title', 'Output'));
  const outputBox = el('pre', 'dpl-output');
  outSection.appendChild(outputBox);
  shell.appendChild(outSection);

  const errSection = el('section', 'dpl-panel dpl-error-panel dpl-hidden');
  errSection.appendChild(el('h2', 'dpl-section-title dpl-error-title', 'Runtime Error'));
  const errBox = el('div', 'dpl-error-body');
  errSection.appendChild(errBox);
  shell.appendChild(errSection);

  const varSection = el('section', 'dpl-panel');
  varSection.appendChild(el('h2', 'dpl-section-title', 'Variables'));
  const varContainer = el('div', 'dpl-vars');
  varSection.appendChild(varContainer);
  shell.appendChild(varSection);

  root.appendChild(shell);

  function renderVariables(vars) {{
    clearNode(varContainer);
    if (!vars || vars.length === 0) {{
      varContainer.appendChild(el('p', 'dpl-muted', 'No top-level START variables recorded.'));
      return;
    }}
    const table = el('table', 'dpl-table');
    const thead = document.createElement('thead');
    const hrow = document.createElement('tr');
    hrow.appendChild(el('th', '', 'Name'));
    hrow.appendChild(el('th', '', 'Type'));
    hrow.appendChild(el('th', '', 'Value'));
    thead.appendChild(hrow);
    table.appendChild(thead);

    const tbody = document.createElement('tbody');
    for (const item of vars) {{
      const row = document.createElement('tr');
      row.appendChild(el('td', 'dpl-mono', item.name));
      row.appendChild(el('td', 'dpl-mono dpl-type', item.type));
      row.appendChild(el('td', 'dpl-mono dpl-val', item.value));
      tbody.appendChild(row);
    }}
    table.appendChild(tbody);
    varContainer.appendChild(table);
  }}

  async function execute() {{
    runBtn.disabled = true;
    clearNode(outputBox);
    clearNode(errBox);
    errSection.classList.add('dpl-hidden');
    statusBar.className = 'dpl-status';
    statusBar.textContent = 'Running...';

    const rawInput = inputArea ? inputArea.value : '';
    const inputs = rawInput.length > 0 ? rawInput.split(/\\r?\\n/) : [];
    const started = performance.now();

    try {{
      const res = await runProgram({{
        inputs,
        onPrint(line) {{
          outputBox.appendChild(el('div', 'dpl-output-line', line));
        }},
      }});
      const elapsed = (performance.now() - started).toFixed(2);
      if (res.output.length === 0) {{
        outputBox.appendChild(el('div', 'dpl-muted', 'Program finished with no printed output.'));
      }}
      renderVariables(res.variables);
      statusBar.className = 'dpl-status dpl-status-ok';
      statusBar.textContent = `Exited 0 · ${{res.steps}} steps · ${{elapsed}} ms`;
    }} catch (err) {{
      const elapsed = (performance.now() - started).toFixed(2);
      statusBar.className = 'dpl-status dpl-status-err';
      statusBar.textContent = `Failed · ${{elapsed}} ms`;
      errSection.classList.remove('dpl-hidden');

      if (err instanceof DPLRuntimeError) {{
        errBox.appendChild(
          el('div', 'dpl-error-meta', `${{err.stage}} error · ${{err.code}} · Line ${{err.line}}, Col ${{err.column}}`)
        );
        errBox.appendChild(el('p', 'dpl-error-msg', err.message));
        if (err.hint) {{
          errBox.appendChild(el('p', 'dpl-muted', `Hint: ${{err.hint}}`));
        }}
      }} else {{
        errBox.appendChild(el('p', 'dpl-error-msg', err instanceof Error ? err.message : 'Unexpected runtime error.'));
      }}
    }} finally {{
      runBtn.disabled = false;
    }}
  }}

  runBtn.addEventListener('click', () => {{
    void execute();
  }});

  clearBtn.addEventListener('click', () => {{
    clearNode(outputBox);
    clearNode(errBox);
    errSection.classList.add('dpl-hidden');
    renderVariables([]);
    statusBar.className = 'dpl-status';
    statusBar.textContent = 'Cleared';
  }});

  renderVariables([]);
  if (!APP_META.usesInput || (APP_META.defaultInputs && APP_META.defaultInputs.length > 0)) {{
    void execute();
  }}
}}

if (document.readyState === 'loading') {{
  document.addEventListener('DOMContentLoaded', mount);
}} else {{
  mount();
}}
"""

    # ------------------------------------------------------------------
    # Runtime compatibility layer (`src/runtime.js`)
    # ------------------------------------------------------------------

    def _emit_runtime_module(self) -> str:
        return f"""// Dolphin Language (DPL) ES2022 Runtime Compatibility Layer (v{WEB_BACKEND_VERSION})
// Enforces execution bounds matching the reference Python AST interpreter and VM.
// Pure ES2022 module with no dynamic code execution, raw HTML sinks, filesystem, or network access.

const CLOSURE_TAG = Symbol('dpl.closure');
const MAP_TAG = Symbol('dpl.map');

export const DEFAULT_LIMITS = Object.freeze({{
  maxSteps: {DEFAULT_VM_MAX_STEPS},
  maxLoopIterations: {MAX_LOOP_ITERATIONS},
  maxCallDepth: {MAX_CALL_DEPTH},
  maxOutputLines: {MAX_OUTPUT_LINES},
  maxStringLen: {MAX_STRING_LEN},
  maxCollectionItems: {MAX_COLLECTION_ITEMS},
  maxOutputChars: {MAX_TOTAL_OUTPUT_CHARS},
}});

export class DPLRuntimeError extends Error {{
  constructor(message, line = 1, column = 1, code = 'RUNTIME_ERROR', hint = null) {{
    super(String(message));
    this.name = 'DPLRuntimeError';
    this.stage = 'runtime';
    this.severity = 'error';
    this.code = code;
    this.line = line;
    this.column = column;
    this.hint = hint;
  }}

  toJSON() {{
    const out = {{
      stage: this.stage,
      severity: this.severity,
      code: this.code,
      message: this.message,
      line: this.line,
      column: this.column,
    }};
    if (this.hint) out.hint = this.hint;
    return out;
  }}
}}

export function createFrame(fnName, parent = null) {{
  return {{
    fnName,
    parent,
    locals: new Map(),
    temps: new Map(),
    loopCounts: new Map(),
    savedRangeVars: new Map(),
  }};
}}

export function createClosure(name, params, fn, parent) {{
  return Object.freeze({{
    [CLOSURE_TAG]: true,
    name,
    params,
    fn,
    parent,
  }});
}}

function isClosure(val) {{
  return val !== null && typeof val === 'object' && val[CLOSURE_TAG] === true;
}}

function isDplMap(val) {{
  return val !== null && typeof val === 'object' && val[MAP_TAG] === true;
}}

function isNumber(val) {{
  return typeof val === 'number' && Number.isFinite(val);
}}

function isWholeNumber(val) {{
  return isNumber(val) && Number.isInteger(val);
}}

function normalizeZero(n) {{
  return Object.is(n, -0) ? 0 : n;
}}

function bankersRound(value, digits = 0) {{
  const d = Math.trunc(digits);
  if (d === 0) {{
    const f = Math.floor(value);
    const diff = value - f;
    if (Math.abs(diff - 0.5) < 1e-12) {{
      return normalizeZero(f % 2 === 0 ? f : f + 1);
    }}
    return normalizeZero(Math.round(value));
  }}
  const factor = Math.pow(10, d);
  if (!Number.isFinite(factor) || factor === 0) return normalizeZero(value);
  const scaled = value * factor;
  const f = Math.floor(scaled);
  const diff = scaled - f;
  let rounded;
  if (Math.abs(diff - 0.5) < 1e-9) {{
    rounded = f % 2 === 0 ? f : f + 1;
  }} else {{
    rounded = Math.round(scaled);
  }}
  return normalizeZero(rounded / factor);
}}

function typeName(val) {{
  if (val === null || val === undefined) return 'NULL';
  if (typeof val === 'boolean') return 'BOOLEAN';
  if (typeof val === 'number') return 'NUMBER';
  if (typeof val === 'string') return 'STRING';
  if (Array.isArray(val)) return 'LIST';
  if (isDplMap(val)) return 'MAP';
  if (isClosure(val)) return 'FUNCTION';
  return 'UNKNOWN';
}}

export function formatValue(val) {{
  if (val === null || val === undefined) return 'NULL';
  if (typeof val === 'boolean') return val ? 'TRUE' : 'FALSE';
  if (typeof val === 'number') {{
    const n = normalizeZero(val);
    return Number.isInteger(n) ? String(n) : String(n);
  }}
  if (Array.isArray(val)) {{
    return '[' + val.map((item) => formatValue(item)).join(', ') + ']';
  }}
  if (isDplMap(val)) {{
    const parts = [];
    for (const key of Object.keys(val)) {{
      parts.push(`${{key}}: ${{formatValue(val[key])}}`);
    }}
    return '{{' + parts.join(', ') + '}}';
  }}
  return String(val);
}}

function toPlainJson(val) {{
  if (val === null || val === undefined) return null;
  if (Array.isArray(val)) return val.map(toPlainJson);
  if (isDplMap(val)) {{
    const out = Object.create(null);
    for (const key of Object.keys(val)) {{
      out[key] = toPlainJson(val[key]);
    }}
    return out;
  }}
  return val;
}}

function newNullProtoMap() {{
  const obj = Object.create(null);
  Object.defineProperty(obj, MAP_TAG, {{ value: true, enumerable: false }});
  return obj;
}}

function deepEqual(a, b) {{
  if (isNumber(a) && isNumber(b)) return a === b;
  if (typeName(a) !== typeName(b)) return false;
  if (Array.isArray(a) && Array.isArray(b)) {{
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i += 1) {{
      if (!deepEqual(a[i], b[i])) return false;
    }}
    return true;
  }}
  if (isDplMap(a) && isDplMap(b)) {{
    const keysA = Object.keys(a);
    const keysB = Object.keys(b);
    if (keysA.length !== keysB.length) return false;
    for (const k of keysA) {{
      if (!Object.prototype.hasOwnProperty.call(b, k)) return false;
      if (!deepEqual(a[k], b[k])) return false;
    }}
    return true;
  }}
  return a === b;
}}

function gcdInt(a, b) {{
  let x = Math.abs(Math.trunc(a));
  let y = Math.abs(Math.trunc(b));
  while (y !== 0) {{
    const t = x % y;
    x = y;
    y = t;
  }}
  return x;
}}

export class DPLRuntime {{
  constructor(options = {{}}) {{
    this.inputs = Array.isArray(options.inputs) ? options.inputs.map((v) => String(v)) : [];
    this.inputIndex = 0;
    this.onPrint = typeof options.onPrint === 'function' ? options.onPrint : null;
    this.onInput = typeof options.onInput === 'function' ? options.onInput : null;

    this.maxSteps = options.maxSteps ?? DEFAULT_LIMITS.maxSteps;
    this.maxLoopIterations = options.maxLoopIterations ?? DEFAULT_LIMITS.maxLoopIterations;
    this.maxCallDepth = options.maxCallDepth ?? DEFAULT_LIMITS.maxCallDepth;
    this.maxOutputLines = options.maxOutputLines ?? DEFAULT_LIMITS.maxOutputLines;
    this.maxStringLen = options.maxStringLen ?? DEFAULT_LIMITS.maxStringLen;
    this.maxCollectionItems = options.maxCollectionItems ?? DEFAULT_LIMITS.maxCollectionItems;
    this.maxOutputChars = options.maxOutputChars ?? DEFAULT_LIMITS.maxOutputChars;

    this.steps = 0;
    this.callDepth = 0;
    this.collectionItems = 0;
    this.output = [];
    this.outputChars = 0;
  }}

  step(line) {{
    this.steps += 1;
    if (this.steps > this.maxSteps) {{
      throw new DPLRuntimeError(
        `Execution step limit (${{this.maxSteps.toLocaleString('en-US')}}) exceeded.`,
        line,
        1,
        'STEP_LIMIT',
        'Check for infinite loops or reduce workload size.'
      );
    }}
  }}

  readTemp(frame, name, line) {{
    if (!frame.temps.has(name)) {{
      throw new DPLRuntimeError(`Uninitialized IR register '${{name}}'.`, line, 1, 'UNINIT_TEMP');
    }}
    return frame.temps.get(name);
  }}

  getVar(frame, name, line) {{
    let cur = frame;
    while (cur !== null) {{
      if (cur.locals.has(name)) return cur.locals.get(name);
      cur = cur.parent;
    }}
    throw new DPLRuntimeError(`Undeclared variable '${{name}}'.`, line, 1, 'UNDECLARED_VAR');
  }}

  setVar(frame, name, value, line) {{
    let cur = frame;
    while (cur !== null) {{
      if (cur.locals.has(name)) {{
        cur.locals.set(name, value);
        return;
      }}
      cur = cur.parent;
    }}
    throw new DPLRuntimeError(`Undeclared variable '${{name}}'.`, line, 1, 'UNDECLARED_VAR');
  }}

  saveRangeVar(frame, name) {{
    const existed = frame.locals.has(name);
    const oldVal = existed ? frame.locals.get(name) : undefined;
    let stack = frame.savedRangeVars.get(name);
    if (!stack) {{
      stack = [];
      frame.savedRangeVars.set(name, stack);
    }}
    stack.push({{ existed, oldVal }});
  }}

  restoreRangeVar(frame, name) {{
    const stack = frame.savedRangeVars.get(name);
    if (!stack || stack.length === 0) return;
    const prev = stack.pop();
    if (prev.existed) {{
      frame.locals.set(name, prev.oldVal);
    }} else {{
      frame.locals.delete(name);
    }}
  }}

  validateRepeatCount(rawCount, line) {{
    if (!isNumber(rawCount)) {{
      throw new DPLRuntimeError(
        `REPEAT count must be a NUMBER, got ${{typeName(rawCount)}}.`,
        line,
        1,
        'TYPE_ERROR'
      );
    }}
    if (!Number.isInteger(rawCount)) {{
      throw new DPLRuntimeError(
        `REPEAT count must be a whole integer, got ${{rawCount}}.`,
        line,
        1,
        'TYPE_ERROR'
      );
    }}
    if (rawCount < 0) {{
      throw new DPLRuntimeError(
        `REPEAT count cannot be negative (${{rawCount}}).`,
        line,
        1,
        'VALUE_ERROR'
      );
    }}
    if (rawCount > this.maxLoopIterations) {{
      throw new DPLRuntimeError(
        `REPEAT count (${{rawCount.toLocaleString('en-US')}}) exceeds sandbox limit of ${{this.maxLoopIterations.toLocaleString('en-US')}}.`,
        line,
        1,
        'LOOP_LIMIT'
      );
    }}
  }}

  validateRangeBounds(frame, varName, endVal, line) {{
    const startVal = frame.locals.get(varName);
    if (!isNumber(startVal) || !isNumber(endVal)) {{
      throw new DPLRuntimeError(
        'REPEAT range bounds (FROM / TO) must be NUMBER values.',
        line,
        1,
        'TYPE_ERROR'
      );
    }}
    const startI = Math.trunc(startVal);
    const endI = Math.trunc(endVal);
    frame.locals.set(varName, startI);
    const total = endI >= startI ? endI - startI + 1 : 0;
    if (total > this.maxLoopIterations) {{
      throw new DPLRuntimeError(
        `REPEAT range (${{total.toLocaleString('en-US')}} iterations) exceeds sandbox limit of ${{this.maxLoopIterations.toLocaleString('en-US')}}.`,
        line,
        1,
        'LOOP_LIMIT'
      );
    }}
  }}

  checkLoopBackedge(frame, headerIp, line) {{
    const next = (frame.loopCounts.get(headerIp) ?? 0) + 1;
    frame.loopCounts.set(headerIp, next);
    if (next > this.maxLoopIterations) {{
      throw new DPLRuntimeError(
        `Loop exceeded sandbox limit of ${{this.maxLoopIterations.toLocaleString('en-US')}} iterations.`,
        line,
        1,
        'LOOP_LIMIT'
      );
    }}
  }}

  isTruthy(val) {{
    if (val === null || val === undefined || val === false) return false;
    if (typeof val === 'number' && val === 0) return false;
    if (typeof val === 'string' && val.length === 0) return false;
    if (Array.isArray(val) && val.length === 0) return false;
    if (isDplMap(val) && Object.keys(val).length === 0) return false;
    return true;
  }}

  _requireNumbers(sym, left, right, line) {{
    if (!isNumber(left) || !isNumber(right)) {{
      throw new DPLRuntimeError(
        `Operator '${{sym}}' requires NUMBER operands, got ${{typeName(left)}} and ${{typeName(right)}}.`,
        line,
        1,
        'TYPE_ERROR'
      );
    }}
  }}

  _checkFiniteResult(val, line) {{
    if (!Number.isFinite(val)) {{
      throw new DPLRuntimeError('Numeric overflow or non-finite result.', line, 1, 'MATH_ERROR');
    }}
    return normalizeZero(val);
  }}

  add(left, right, line) {{
    if (isNumber(left) && isNumber(right)) {{
      return this._checkFiniteResult(left + right, line);
    }}
    if (typeof left === 'string' || typeof right === 'string') {{
      const combined = formatValue(left) + formatValue(right);
      if (combined.length > this.maxStringLen) {{
        throw new DPLRuntimeError(
          `String concatenation exceeds maximum length of ${{this.maxStringLen}} characters.`,
          line,
          1,
          'STRING_LIMIT'
        );
      }}
      return combined;
    }}
    throw new DPLRuntimeError(
      `Operator '+' cannot combine ${{typeName(left)}} and ${{typeName(right)}}.`,
      line,
      1,
      'TYPE_ERROR'
    );
  }}

  sub(left, right, line) {{
    this._requireNumbers('-', left, right, line);
    return this._checkFiniteResult(left - right, line);
  }}

  mul(left, right, line) {{
    this._requireNumbers('*', left, right, line);
    return this._checkFiniteResult(left * right, line);
  }}

  div(left, right, line) {{
    this._requireNumbers('/', left, right, line);
    if (right === 0) {{
      throw new DPLRuntimeError(
        'Division by zero.',
        line,
        1,
        'DIVISION_BY_ZERO',
        'Guard division with an IF divisor != 0 check.'
      );
    }}
    return this._checkFiniteResult(left / right, line);
  }}

  mod(left, right, line) {{
    this._requireNumbers('%', left, right, line);
    if (right === 0) {{
      throw new DPLRuntimeError('Modulo by zero.', line, 1, 'MODULO_BY_ZERO');
    }}
    // Python-compatible modulo sign (sign of divisor)
    return normalizeZero(((left % right) + right) % right);
  }}

  eq(left, right) {{
    return deepEqual(left, right);
  }}

  cmp(sym, left, right, line) {{
    if ((isNumber(left) && isNumber(right)) || (typeof left === 'string' && typeof right === 'string')) {{
      if (sym === '<') return left < right;
      if (sym === '<=') return left <= right;
      if (sym === '>') return left > right;
      return left >= right;
    }}
    throw new DPLRuntimeError(
      `Operator '${{sym}}' cannot compare ${{typeName(left)}} and ${{typeName(right)}}.`,
      line,
      1,
      'TYPE_ERROR'
    );
  }}

  neg(val, line) {{
    if (!isNumber(val)) {{
      throw new DPLRuntimeError(
        `Unary '-' requires a NUMBER operand, got ${{typeName(val)}}.`,
        line,
        1,
        'TYPE_ERROR'
      );
    }}
    return normalizeZero(-val);
  }}

  _chargeItems(count, line) {{
    this.collectionItems += count;
    if (this.collectionItems > this.maxCollectionItems) {{
      throw new DPLRuntimeError(
        `Memory allocation limit (${{this.maxCollectionItems.toLocaleString('en-US')}} collection items) exceeded.`,
        line,
        1,
        'MEMORY_LIMIT'
      );
    }}
  }}

  makeList(items, line) {{
    if (items.length > 0) this._chargeItems(items.length, line);
    return items;
  }}

  makeMap(flatPairs, line) {{
    const map = newNullProtoMap();
    const pairCount = Math.floor(flatPairs.length / 2);
    if (pairCount > 0) this._chargeItems(pairCount, line);
    for (let i = 0; i < flatPairs.length; i += 2) {{
      const k = formatValue(flatPairs[i]);
      map[k] = flatPairs[i + 1];
    }}
    return map;
  }}

  indexGet(target, idx, line) {{
    if (Array.isArray(target)) {{
      if (!isWholeNumber(idx)) {{
        throw new DPLRuntimeError('LIST index must be an integer.', line, 1, 'INDEX_ERROR');
      }}
      if (idx < 0 || idx >= target.length) {{
        throw new DPLRuntimeError(
          `LIST index ${{idx}} out of bounds (len ${{target.length}}).`,
          line,
          1,
          'INDEX_ERROR'
        );
      }}
      return target[idx];
    }}
    if (isDplMap(target)) {{
      const k = formatValue(idx);
      return Object.prototype.hasOwnProperty.call(target, k) ? target[k] : null;
    }}
    if (typeof target === 'string') {{
      if (!isWholeNumber(idx)) {{
        throw new DPLRuntimeError('STRING index must be an integer.', line, 1, 'INDEX_ERROR');
      }}
      return idx >= 0 && idx < target.length ? target[idx] : '';
    }}
    throw new DPLRuntimeError(`Cannot index into ${{typeName(target)}}.`, line, 1, 'TYPE_ERROR');
  }}

  indexSet(target, idx, val, line) {{
    if (Array.isArray(target)) {{
      if (!isWholeNumber(idx)) {{
        throw new DPLRuntimeError('LIST index must be an integer.', line, 1, 'INDEX_ERROR');
      }}
      if (idx < 0 || idx >= target.length) {{
        throw new DPLRuntimeError(
          `LIST index ${{idx}} out of bounds (len ${{target.length}}).`,
          line,
          1,
          'INDEX_ERROR'
        );
      }}
      target[idx] = val;
      return;
    }}
    if (isDplMap(target)) {{
      const k = formatValue(idx);
      if (!Object.prototype.hasOwnProperty.call(target, k)) {{
        this._chargeItems(1, line);
      }}
      target[k] = val;
      return;
    }}
    throw new DPLRuntimeError(
      `Cannot assign by index on ${{typeName(target)}}.`,
      line,
      1,
      'TYPE_ERROR'
    );
  }}

  emitOutput(text, line) {{
    if (this.output.length >= this.maxOutputLines) {{
      throw new DPLRuntimeError(
        `Output line limit (${{this.maxOutputLines.toLocaleString('en-US')}}) exceeded.`,
        line,
        1,
        'OUTPUT_LIMIT'
      );
    }}
    this.outputChars += text.length;
    if (this.outputChars > this.maxOutputChars) {{
      throw new DPLRuntimeError(
        `Output size limit (${{this.maxOutputChars.toLocaleString('en-US')}} chars) exceeded.`,
        line,
        1,
        'OUTPUT_LIMIT'
      );
    }}
    this.output.push(text);
    if (this.onPrint) this.onPrint(text);
  }}

  print(values, line) {{
    this.emitOutput(values.map((v) => formatValue(v)).join(' '), line);
  }}

  async readInput(promptVal, line) {{
    const promptText = promptVal === null || promptVal === undefined ? null : formatValue(promptVal);
    if (promptText !== null) {{
      this.emitOutput(promptText, line);
    }}
    if (this.inputIndex < this.inputs.length) {{
      const raw = String(this.inputs[this.inputIndex]);
      this.inputIndex += 1;
      return raw.slice(0, this.maxStringLen);
    }}
    if (this.onInput) {{
      const supplied = await this.onInput(promptText);
      if (supplied !== null && supplied !== undefined) {{
        this.inputIndex += 1;
        return String(supplied).slice(0, this.maxStringLen);
      }}
    }}
    throw new DPLRuntimeError(
      'Program requested INPUT, but no input value was provided.',
      line,
      1,
      'MISSING_INPUT',
      'Enter one line per INPUT statement in the Program Input box before clicking Run.'
    );
  }}

  async call(frame, name, args, line) {{
    if (name.includes('.')) {{
      return this._callStdlib(name, args, line);
    }}
    const builtin = this._tryBuiltin(name, args, line);
    if (builtin.handled) return builtin.value;

    const fnObj = this.getVar(frame, name, line);
    if (!isClosure(fnObj)) {{
      throw new DPLRuntimeError(`'${{name}}' is not callable.`, line, 1, 'TYPE_ERROR');
    }}
    if (args.length !== fnObj.params.length) {{
      throw new DPLRuntimeError(
        `Function '${{name}}' expects ${{fnObj.params.length}} argument(s), got ${{args.length}}.`,
        line,
        1,
        'ARITY_ERROR'
      );
    }}
    if (this.callDepth >= this.maxCallDepth) {{
      throw new DPLRuntimeError(
        `Maximum call stack depth (${{this.maxCallDepth}}) exceeded while calling '${{name}}'.`,
        line,
        1,
        'STACK_OVERFLOW',
        'Verify recursive functions have a valid base case.'
      );
    }}
    this.callDepth += 1;
    try {{
      const callFrame = createFrame(name, fnObj.parent);
      for (let i = 0; i < fnObj.params.length; i += 1) {{
        callFrame.locals.set(fnObj.params[i], args[i]);
      }}
      const res = await fnObj.fn(this, callFrame);
      return res === undefined ? null : res;
    }} finally {{
      this.callDepth -= 1;
    }}
  }}

  _tryBuiltin(name, args, line) {{
    switch (name) {{
      case 'LEN': {{
        const v = args[0];
        if (typeof v === 'string' || Array.isArray(v)) return {{ handled: true, value: v.length }};
        if (isDplMap(v)) return {{ handled: true, value: Object.keys(v).length }};
        throw new DPLRuntimeError(
          `LEN() expects a STRING, LIST, or MAP argument, got ${{typeName(v)}}.`,
          line,
          1,
          'TYPE_ERROR'
        );
      }}
      case 'PUSH': {{
        if (!Array.isArray(args[0])) {{
          throw new DPLRuntimeError(`PUSH() expects a LIST, got ${{typeName(args[0])}}.`, line, 1, 'TYPE_ERROR');
        }}
        this._chargeItems(1, line);
        args[0].push(args[1]);
        return {{ handled: true, value: args[0].length }};
      }}
      case 'POP': {{
        if (!Array.isArray(args[0])) {{
          throw new DPLRuntimeError(`POP() expects a LIST, got ${{typeName(args[0])}}.`, line, 1, 'TYPE_ERROR');
        }}
        if (args[0].length === 0) {{
          throw new DPLRuntimeError('POP() called on an empty LIST.', line, 1, 'INDEX_ERROR');
        }}
        return {{ handled: true, value: args[0].pop() }};
      }}
      case 'KEYS': {{
        if (!isDplMap(args[0])) {{
          throw new DPLRuntimeError(`KEYS() expects a MAP, got ${{typeName(args[0])}}.`, line, 1, 'TYPE_ERROR');
        }}
        return {{ handled: true, value: Object.keys(args[0]) }};
      }}
      case 'HAS': {{
        if (!isDplMap(args[0])) {{
          throw new DPLRuntimeError(`HAS() expects a MAP, got ${{typeName(args[0])}}.`, line, 1, 'TYPE_ERROR');
        }}
        const key = formatValue(args[1]);
        return {{ handled: true, value: Object.prototype.hasOwnProperty.call(args[0], key) }};
      }}
      case 'CHAR_AT': {{
        if (typeof args[0] !== 'string' || !isNumber(args[1])) {{
          throw new DPLRuntimeError('CHAR_AT() expects (STRING, NUMBER).', line, 1, 'TYPE_ERROR');
        }}
        const idx = Math.trunc(args[1]);
        return {{ handled: true, value: idx >= 0 && idx < args[0].length ? args[0][idx] : '' }};
      }}
      case 'SUBSTR': {{
        if (typeof args[0] !== 'string' || !isNumber(args[1]) || !isNumber(args[2])) {{
          throw new DPLRuntimeError('SUBSTR() expects (STRING, NUMBER, NUMBER).', line, 1, 'TYPE_ERROR');
        }}
        const start = Math.max(0, Math.trunc(args[1]));
        const end = Math.max(0, Math.trunc(args[2]));
        return {{ handled: true, value: end <= start ? '' : args[0].slice(start, end) }};
      }}
      case 'STR_FIND': {{
        if (typeof args[0] !== 'string' || typeof args[1] !== 'string') {{
          throw new DPLRuntimeError('STR_FIND() expects (STRING, STRING).', line, 1, 'TYPE_ERROR');
        }}
        return {{ handled: true, value: args[0].indexOf(args[1]) }};
      }}
      case 'JOIN': {{
        if (!Array.isArray(args[0]) || typeof args[1] !== 'string') {{
          throw new DPLRuntimeError('JOIN() expects (LIST, STRING).', line, 1, 'TYPE_ERROR');
        }}
        const joined = args[0].map((v) => formatValue(v)).join(args[1]);
        if (joined.length > this.maxStringLen) {{
          throw new DPLRuntimeError('JOIN() result exceeds maximum string length.', line, 1, 'STRING_LIMIT');
        }}
        return {{ handled: true, value: joined }};
      }}
      case 'SPLIT': {{
        if (typeof args[0] !== 'string' || typeof args[1] !== 'string') {{
          throw new DPLRuntimeError('SPLIT() expects (STRING, STRING).', line, 1, 'TYPE_ERROR');
        }}
        const parts = args[1] === '' ? Array.from(args[0]) : args[0].split(args[1]);
        return {{ handled: true, value: parts }};
      }}
      case 'IS_ALPHA':
        return {{ handled: true, value: typeof args[0] === 'string' && args[0].length > 0 && /^\\p{{L}}+$/u.test(args[0]) }};
      case 'IS_DIGIT':
        return {{ handled: true, value: typeof args[0] === 'string' && args[0].length > 0 && /^[0-9]+$/.test(args[0]) }};
      case 'IS_ALNUM':
        return {{ handled: true, value: typeof args[0] === 'string' && args[0].length > 0 && /^[\\p{{L}}0-9]+$/u.test(args[0]) }};
      case 'ORD': {{
        if (typeof args[0] !== 'string' || Array.from(args[0]).length !== 1) {{
          throw new DPLRuntimeError('ORD() expects a single-character STRING.', line, 1, 'TYPE_ERROR');
        }}
        return {{ handled: true, value: args[0].codePointAt(0) }};
      }}
      case 'CHR': {{
        if (!isNumber(args[0])) {{
          throw new DPLRuntimeError('CHR() expects a NUMBER.', line, 1, 'TYPE_ERROR');
        }}
        const cp = Math.trunc(args[0]);
        if (cp < 0 || cp > 0x10ffff) {{
          throw new DPLRuntimeError('CHR() code point out of range.', line, 1, 'VALUE_ERROR');
        }}
        return {{ handled: true, value: String.fromCodePoint(cp) }};
      }}
      case 'JSON_STR': {{
        const serialized = JSON.stringify(toPlainJson(args[0]));
        if (serialized.length > this.maxStringLen) {{
          throw new DPLRuntimeError('JSON_STR() result exceeds maximum string length.', line, 1, 'STRING_LIMIT');
        }}
        return {{ handled: true, value: serialized }};
      }}
      case 'TO_NUM': {{
        const val = args[0];
        if (isNumber(val)) return {{ handled: true, value: normalizeZero(val) }};
        if (typeof val === 'boolean') return {{ handled: true, value: val ? 1 : 0 }};
        if (typeof val === 'string') {{
          const s = val.trim();
          if (s.length > 0 && /^[+-]?(?:\\d+\\.?\\d*|\\.\\d+)$/.test(s)) {{
            const parsed = Number(s);
            if (Number.isFinite(parsed)) return {{ handled: true, value: normalizeZero(parsed) }};
          }}
          throw new DPLRuntimeError(`TO_NUM() could not convert string '${{val}}' to a NUMBER.`, line, 1, 'VALUE_ERROR');
        }}
        throw new DPLRuntimeError(`TO_NUM() cannot convert ${{typeName(val)}} to NUMBER.`, line, 1, 'TYPE_ERROR');
      }}
      case 'TO_STR':
        return {{ handled: true, value: formatValue(args[0]) }};
      case 'TYPE':
        return {{ handled: true, value: typeName(args[0]) }};
      case 'ABS': {{
        if (!isNumber(args[0])) {{
          throw new DPLRuntimeError(`ABS() expects a NUMBER, got ${{typeName(args[0])}}.`, line, 1, 'TYPE_ERROR');
        }}
        return {{ handled: true, value: normalizeZero(Math.abs(args[0])) }};
      }}
      case 'ROUND': {{
        if (!isNumber(args[0])) {{
          throw new DPLRuntimeError(`ROUND() expects a NUMBER, got ${{typeName(args[0])}}.`, line, 1, 'TYPE_ERROR');
        }}
        if (args.length === 2) {{
          if (!isNumber(args[1])) {{
            throw new DPLRuntimeError('ROUND() precision must be a NUMBER.', line, 1, 'TYPE_ERROR');
          }}
          return {{ handled: true, value: bankersRound(args[0], args[1]) }};
        }}
        return {{ handled: true, value: bankersRound(args[0], 0) }};
      }}
      default:
        return {{ handled: false, value: null }};
    }}
  }}

  _callStdlib(callee, args, line) {{
    const dot = callee.indexOf('.');
    const mod = callee.slice(0, dot);
    const fn = callee.slice(dot + 1);

    if (mod === 'STRING') {{
      const s = (i) => {{
        if (typeof args[i] !== 'string') {{
          throw new DPLRuntimeError(`${{callee}}() expects STRING argument.`, line, 1, 'TYPE_ERROR');
        }}
        return args[i];
      }};
      switch (fn) {{
        case 'UPPER': return s(0).toUpperCase();
        case 'LOWER': return s(0).toLowerCase();
        case 'TRIM': return s(0).trim();
        case 'CONTAINS': return s(0).includes(s(1));
        case 'STARTS_WITH': return s(0).startsWith(s(1));
        case 'ENDS_WITH': return s(0).endsWith(s(1));
        case 'REPLACE': {{
          const out = s(0).split(s(1)).join(s(2));
          if (out.length > this.maxStringLen) {{
            throw new DPLRuntimeError('STRING.REPLACE() exceeds maximum string length.', line, 1, 'STRING_LIMIT');
          }}
          return out;
        }}
        case 'SPLIT': return s(1) === '' ? Array.from(s(0)) : s(0).split(s(1));
        case 'JOIN': {{
          if (!Array.isArray(args[0])) {{
            throw new DPLRuntimeError('STRING.JOIN() expects (LIST, STRING).', line, 1, 'TYPE_ERROR');
          }}
          const sep = s(1);
          const out = args[0].map((v) => formatValue(v)).join(sep);
          if (out.length > this.maxStringLen) {{
            throw new DPLRuntimeError('STRING.JOIN() exceeds maximum string length.', line, 1, 'STRING_LIMIT');
          }}
          return out;
        }}
        case 'SUBSTR': {{
          const str = s(0);
          if (!isNumber(args[1]) || !isNumber(args[2])) {{
            throw new DPLRuntimeError('STRING.SUBSTR() expects (STRING, NUMBER, NUMBER).', line, 1, 'TYPE_ERROR');
          }}
          const a = Math.max(0, Math.trunc(args[1]));
          const b = Math.max(0, Math.trunc(args[2]));
          return b <= a ? '' : str.slice(a, b);
        }}
        case 'LEN': return s(0).length;
        case 'REPEAT': {{
          const str = s(0);
          if (!isWholeNumber(args[1]) || args[1] < 0) {{
            throw new DPLRuntimeError('STRING.REPEAT() count must be a non-negative integer.', line, 1, 'VALUE_ERROR');
          }}
          if (str.length * args[1] > this.maxStringLen) {{
            throw new DPLRuntimeError('STRING.REPEAT() exceeds maximum string length.', line, 1, 'STRING_LIMIT');
          }}
          return str.repeat(args[1]);
        }}
        case 'REVERSE': return Array.from(s(0)).reverse().join('');
        case 'INDEX_OF': return s(0).indexOf(s(1));
        default: break;
      }}
    }}

    if (mod === 'NUMBER') {{
      const num = (i) => {{
        if (!isNumber(args[i])) {{
          throw new DPLRuntimeError(`${{callee}}() expects NUMBER argument.`, line, 1, 'TYPE_ERROR');
        }}
        return args[i];
      }};
      switch (fn) {{
        case 'PARSE': return this._tryBuiltin('TO_NUM', args, line).value;
        case 'IS_INT': return isWholeNumber(args[0]);
        case 'IS_FLOAT': return isNumber(args[0]) && !Number.isInteger(args[0]);
        case 'IS_EVEN': return isWholeNumber(num(0)) && num(0) % 2 === 0;
        case 'IS_ODD': return isWholeNumber(num(0)) && Math.abs(num(0) % 2) === 1;
        case 'IS_FINITE': return typeof args[0] === 'number' && Number.isFinite(args[0]);
        case 'CLAMP': {{
          const v = num(0), lo = num(1), hi = num(2);
          if (lo > hi) throw new DPLRuntimeError('NUMBER.CLAMP() min cannot exceed max.', line, 1, 'VALUE_ERROR');
          return Math.min(Math.max(v, lo), hi);
        }}
        case 'TO_INT': return normalizeZero(Math.trunc(num(0)));
        case 'TO_FLOAT': return normalizeZero(num(0));
        case 'TO_FIXED': {{
          const v = num(0);
          const d = Math.trunc(num(1));
          if (d < 0 || d > 12) throw new DPLRuntimeError('NUMBER.TO_FIXED() digits must be between 0 and 12.', line, 1, 'VALUE_ERROR');
          return bankersRound(v, d).toFixed(d);
        }}
        default: break;
      }}
    }}

    if (mod === 'BOOLEAN') {{
      switch (fn) {{
        case 'PARSE': {{
          const v = args[0];
          if (typeof v === 'boolean') return v;
          if (typeof v === 'string') {{
            const s = v.trim().toLowerCase();
            if (s === 'true' || s === '1') return true;
            if (s === 'false' || s === '0') return false;
          }}
          throw new DPLRuntimeError('BOOLEAN.PARSE() expects true/false/1/0 or BOOLEAN.', line, 1, 'VALUE_ERROR');
        }}
        case 'TO_BOOL': return this.isTruthy(args[0]);
        case 'AND': return this.isTruthy(args[0]) && this.isTruthy(args[1]);
        case 'OR': return this.isTruthy(args[0]) || this.isTruthy(args[1]);
        case 'NOT': return !this.isTruthy(args[0]);
        case 'XOR': return this.isTruthy(args[0]) !== this.isTruthy(args[1]);
        case 'TO_INT': {{
          if (typeof args[0] !== 'boolean') {{
            throw new DPLRuntimeError('BOOLEAN.TO_INT() expects a BOOLEAN.', line, 1, 'TYPE_ERROR');
          }}
          return args[0] ? 1 : 0;
        }}
        default: break;
      }}
    }}

    if (mod === 'MATH') {{
      const num = (i) => {{
        if (!isNumber(args[i])) {{
          throw new DPLRuntimeError(`${{callee}}() expects NUMBER argument.`, line, 1, 'TYPE_ERROR');
        }}
        return args[i];
      }};
      switch (fn) {{
        case 'PI': return Math.PI;
        case 'E': return Math.E;
        case 'ABS': return normalizeZero(Math.abs(num(0)));
        case 'MIN': return Math.min(num(0), num(1));
        case 'MAX': return Math.max(num(0), num(1));
        case 'FLOOR': return normalizeZero(Math.floor(num(0)));
        case 'CEIL': return normalizeZero(Math.ceil(num(0)));
        case 'ROUND': return args.length === 2 ? bankersRound(num(0), num(1)) : bankersRound(num(0), 0);
        case 'SQRT': {{
          const v = num(0);
          if (v < 0) throw new DPLRuntimeError('MATH.SQRT() domain error: negative input.', line, 1, 'MATH_ERROR');
          return Math.sqrt(v);
        }}
        case 'POW': {{
          const base = num(0), exp = num(1);
          if (Math.abs(exp) > 1000) throw new DPLRuntimeError('MATH.POW() exponent out of bounds.', line, 1, 'MATH_ERROR');
          return this._checkFiniteResult(Math.pow(base, exp), line);
        }}
        case 'SIN': return Math.sin(num(0));
        case 'COS': return Math.cos(num(0));
        case 'TAN': return Math.tan(num(0));
        case 'LOG': {{
          const v = num(0);
          if (v <= 0) throw new DPLRuntimeError('MATH.LOG() domain error: input must be > 0.', line, 1, 'MATH_ERROR');
          return Math.log(v);
        }}
        case 'SIGN': {{
          const v = num(0);
          return v > 0 ? 1 : v < 0 ? -1 : 0;
        }}
        case 'GCD': {{
          const a = num(0), b = num(1);
          if (!Number.isInteger(a) || !Number.isInteger(b)) {{
            throw new DPLRuntimeError('MATH.GCD() expects integer NUMBER arguments.', line, 1, 'TYPE_ERROR');
          }}
          return gcdInt(a, b);
        }}
        default: break;
      }}
    }}

    throw new DPLRuntimeError(
      `Unsupported standard library function '${{callee}}' in web-es2022 runtime.`,
      line,
      1,
      'UNSUPPORTED_STDLIB'
    );
  }}

  snapshot(meta, rootFrame) {{
    const variables = [];
    for (const [name, val] of rootFrame.locals.entries()) {{
      if (isClosure(val)) continue;
      variables.push({{
        name,
        type: typeName(val),
        value: formatValue(val),
      }});
    }}
    return {{
      ok: true,
      appName: meta.appName,
      version: meta.version,
      target: meta.target,
      output: [...this.output],
      steps: this.steps,
      inputsConsumed: this.inputIndex,
      variables,
    }};
  }}
}}
"""

    # ------------------------------------------------------------------
    # Static project files (HTML, CSS, package.json, vite.config.js, README)
    # ------------------------------------------------------------------

    def _emit_index_html(self, app_name: str, mount_selector: str) -> str:
        safe_title = html.escape(app_name, quote=True)
        mount_id = html.escape(mount_selector.lstrip("#"), quote=True)
        csp = (
            "default-src 'none'; "
            "script-src 'self'; "
            "style-src 'self'; "
            "img-src 'self' data:; "
            "font-src 'self'; "
            "connect-src 'none'; "
            "object-src 'none'; "
            "base-uri 'none'; "
            "form-action 'none';"
        )
        return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <meta http-equiv="Content-Security-Policy" content="{csp}" />
    <meta name="referrer" content="no-referrer" />
    <title>{safe_title} — Dolphin Web App</title>
    <link rel="stylesheet" href="./src/styles.css" />
  </head>
  <body>
    <main id="{mount_id}"></main>
    <noscript>
      <p>This Dolphin Language web application requires JavaScript enabled.</p>
    </noscript>
    <script type="module" src="./src/main.js"></script>
  </body>
</html>
"""

    def _emit_styles_css(self) -> str:
        return """:root {
  color-scheme: dark;
  --bg: #0b0e14;
  --surface: #111620;
  --panel: #0e131b;
  --border: #1f2735;
  --text: #e6edf3;
  --muted: #8b98ac;
  --accent: #38bdf8;
  --accent-dark: #07111a;
  --ok: #34d399;
  --err: #fb7185;
  --err-bg: rgba(244, 63, 94, 0.1);
}

* {
  box-sizing: border-box;
}

body {
  margin: 0;
  min-height: 100vh;
  background: var(--bg);
  color: var(--text);
  font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  line-height: 1.5;
}

.dpl-shell {
  max-width: 880px;
  margin: 0 auto;
  padding: 24px 20px 48px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.dpl-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--border);
}

.dpl-title-group {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.dpl-title {
  margin: 0;
  font-size: 1.25rem;
  font-weight: 600;
  letter-spacing: -0.01em;
}

.dpl-meta {
  font-size: 0.75rem;
  color: var(--muted);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.dpl-actions {
  display: flex;
  gap: 8px;
}

.dpl-btn {
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 7px 14px;
  font-size: 0.8rem;
  font-weight: 600;
  cursor: pointer;
}

.dpl-btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.dpl-btn-primary {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--accent-dark);
}

.dpl-btn-secondary {
  background: var(--surface);
  color: var(--text);
}

.dpl-status {
  font-size: 0.78rem;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  color: var(--muted);
}

.dpl-status-ok {
  color: var(--ok);
}

.dpl-status-err {
  color: var(--err);
}

.dpl-panel {
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 14px 16px;
}

.dpl-section-title,
.dpl-label {
  display: block;
  margin: 0 0 10px;
  font-size: 0.78rem;
  font-weight: 600;
  color: var(--muted);
}

.dpl-textarea {
  width: 100%;
  resize: vertical;
  background: var(--bg);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 8px 10px;
  font-size: 0.82rem;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.dpl-output {
  margin: 0;
  min-height: 120px;
  max-height: 360px;
  overflow: auto;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 12px;
  font-size: 0.84rem;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.dpl-output-line {
  white-space: pre-wrap;
  word-break: break-word;
}

.dpl-error-panel {
  border-color: rgba(251, 113, 133, 0.45);
  background: var(--err-bg);
}

.dpl-error-title,
.dpl-error-meta {
  color: var(--err);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 0.8rem;
}

.dpl-error-msg {
  margin: 6px 0 0;
  font-size: 0.88rem;
}

.dpl-hidden {
  display: none;
}

.dpl-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.82rem;
  text-align: left;
}

.dpl-table th,
.dpl-table td {
  padding: 6px 10px 6px 0;
  border-bottom: 1px solid var(--border);
}

.dpl-table th {
  color: var(--muted);
  font-weight: 500;
}

.dpl-mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.dpl-type {
  color: var(--accent);
}

.dpl-val {
  color: var(--ok);
}

.dpl-muted {
  margin: 0;
  color: var(--muted);
  font-size: 0.8rem;
}
"""

    def _emit_package_json(self, app_name: str) -> str:
        slug = _safe_package_slug(app_name)
        pkg = {
            "name": slug,
            "version": "0.1.0",
            "private": True,
            "type": "module",
            "description": f"Dolphin Language (DPL) compiled web application: {app_name}",
            "scripts": {
                "dev": "vite",
                "build": "vite build",
                "preview": "vite preview",
                "serve:static": "python3 -m http.server 4173",
            },
            "devDependencies": {
                "vite": "^6.0.0",
            },
            "dpl": {
                "appName": app_name,
                "target": self.target_name,
                "compilerVersion": WEB_BACKEND_VERSION,
                "sourceFile": self.source_filename,
            },
        }
        return json.dumps(pkg, indent=2) + "\n"

    def _emit_vite_config(self) -> str:
        return """import { defineConfig } from 'vite';

export default defineConfig({
  base: './',
  build: {
    target: 'es2022',
    sourcemap: true,
    outDir: 'dist',
  },
});
"""

    def _emit_readme(self, app_name: str, program: VerifiedIRProgram) -> str:
        safe_name = app_name.replace("\r", "").replace("\n", " ")
        supported_mods = ", ".join(sorted(SUPPORTED_STDLIB_MODULES))
        return f"""# {safe_name}

Compiled from **{self.source_filename}** using the Dolphin Language (DPL) Web Compiler (`web-es2022` v{WEB_BACKEND_VERSION}).

- **DPL Version**: {program.version or '1.0'}
- **Target**: ES2022 JavaScript (zero runtime dependencies)
- **IR Instructions**: {len(program.instructions)}
- **Source Map**: {'`src/program.js.map` (Source Map v3)' if self.include_source_map else 'Disabled'}

## Running Locally

Because the generated output uses standard ES2022 modules, serve it over HTTP (do not open `index.html` directly via `file://`).

### Option 1 — Any static HTTP server (no install needed)
```bash
python3 -m http.server 4173
# Open http://localhost:4173
```

### Option 2 — Vite dev & production build
```bash
npm install
npm run dev
# Or build minified bundle with sourcemaps:
npm run build
```

## Browser Security Restrictions

- Strict Content Security Policy (`default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none';`).
- No inline `<script>` or inline `style` attributes.
- All DOM output uses `textContent` and `createElement` (never `innerHTML`, `eval`, or `new Function`).
- DPL variables are isolated in `Map` instances and DPL maps use null-prototype objects.
- Runtime enforces hard caps on steps, loop iterations, recursion depth, string length, collections, and output size.

## Supported Features in `web-es2022`

- All 35 verified DPL IR opcodes (variables, expressions, `IF`/`ELSE IF`/`ELSE`, `REPEAT`, `REPEAT ... FROM ... TO`, `WHILE`, `BREAK`, `CONTINUE`, top-level and nested `FUNC`, closures, recursion, `LIST`, `MAP`, indexing, `PRINT`, `INPUT`).
- All 21 v0.1/v0.2 built-in functions.
- Pure client-safe standard library modules: {supported_mods}.
- Not supported in standalone static bundles: `AI`, `FILE`, `HTTP` (server-side capabilities), plus remaining Phase 4 modules not yet ported to JS.
"""


def compile_to_web_project(
    code: str,
    *,
    source_filename: str = "main.dpl",
    mount_selector: str = "#dpl-app",
    include_source_map: bool = True,
    default_inputs: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Run Lexer -> Parser -> Semantic -> IR -> IRVerifier -> ES2022WebBackend.

    Never executes generated JavaScript on the host.
    """
    result: Dict[str, Any] = {
        "ok": False,
        "target": "web-es2022",
        "compilerVersion": WEB_BACKEND_VERSION,
        "appName": None,
        "version": None,
        "sourceFile": _safe_filename(source_filename),
        "includeSourceMap": bool(include_source_map),
        "irCount": 0,
        "files": [],
        "totalBytes": 0,
        "warnings": [],
        "errors": [],
        "supportedModules": sorted(SUPPORTED_STDLIB_MODULES),
        "unsupportedServerModules": sorted(PRIVILEGED_SERVER_ONLY_MODULES),
    }

    try:
        tokens = Lexer(code).tokenize()
        program = Parser(tokens).parse()
        result["appName"] = program.app_name
        result["version"] = program.version

        sem = SemanticAnalyzer().analyze(program)
        result["warnings"] = sem["warnings"]
        if not sem["valid"]:
            result["errors"] = sem["errors"]
            return result

        ir_instructions = IRGenerator().generate(program)
        result["irCount"] = len(ir_instructions)
        verified = IRVerifier().verify(ir_instructions)

        imported = [imp.path for imp in program.imports]
        backend = ES2022WebBackend(
            source_filename=source_filename,
            source_code=code,
            mount_selector=mount_selector,
            include_source_map=include_source_map,
            imported_modules=imported,
            default_inputs=default_inputs,
        )
        artifacts = backend.emit_verified(program.app_name, verified)
        files = [
            {
                "path": art.path,
                "content": art.content,
                "bytes": len(art.content.encode("utf-8")),
            }
            for art in artifacts
        ]
        result["ok"] = True
        result["files"] = files
        result["totalBytes"] = sum(f["bytes"] for f in files)
    except (DPLError, IRVerificationError) as err:
        result["errors"].append(err.to_diagnostic().to_dict())
    except Exception:  # pragma: no cover - never leak host internals
        result["errors"].append(
            {
                "stage": "compiler",
                "severity": "error",
                "message": "Internal compiler error while generating web project.",
                "line": 1,
                "column": 1,
            }
        )

    return result
