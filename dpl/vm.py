"""Native Virtual Machine and IR Verifier for Dolphin Language (DPL).

Executes the verified Three-Address Intermediate Representation (IR) produced by
`dpl.ir.IRGenerator` (or the self-hosting compiler `dpl/selfhost/ir.dpl`) without
modifying the IR format. Enforces execution, loop, recursion, memory, string,
and output bounds identical to the reference AST interpreter.
"""

from dataclasses import dataclass, field
from enum import Enum
import json
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from .ai_stdlib import DPLAIClient
from .errors import DPLRuntimeError, IRVerificationError
from .stdlib import StdlibRuntime
from .interpreter import (
    MAX_CALL_DEPTH,
    MAX_COLLECTION_ITEMS,
    MAX_LOOP_ITERATIONS,
    MAX_OUTPUT_LINES,
    MAX_STRING_LEN,
    MAX_TOTAL_OUTPUT_CHARS,
    _format_value,
    _is_number,
    _is_truthy,
    _type_name,
)
from .ir import IRInstruction

# IR lowers each AST statement into ~3-5 three-address instructions.
DEFAULT_VM_MAX_STEPS = 250_000

_TEMP_RE = re.compile(r"^t\d+$")
_VAR_RE = re.compile(r"^\$[A-Za-z_][A-Za-z0-9_]*$")
_LABEL_RE = re.compile(r"^L_[A-Za-z0-9_]+$")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CALLEE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?$")

_MISSING = object()


class IROpcode(str, Enum):
    """Canonical 35-opcode DPL Three-Address IR instruction set."""

    # Module metadata
    HEADER = "HEADER"
    APP = "APP"

    # Control flow & lifecycle
    LABEL = "LABEL"
    JMP = "JMP"
    JMP_IF_FALSE = "JMP_IF_FALSE"
    HALT = "HALT"

    # Functions
    FUNC_BEGIN = "FUNC_BEGIN"
    FUNC_END = "FUNC_END"
    CALL = "CALL"
    RET = "RET"

    # Data & variables
    LOAD_CONST = "LOAD_CONST"
    LOAD = "LOAD"
    DECL_STORE = "DECL_STORE"
    STORE = "STORE"

    # Arithmetic
    ADD = "ADD"
    SUB = "SUB"
    MUL = "MUL"
    DIV = "DIV"
    MOD = "MOD"

    # Comparisons
    CMP_EQ = "CMP_EQ"
    CMP_NE = "CMP_NE"
    CMP_LT = "CMP_LT"
    CMP_LE = "CMP_LE"
    CMP_GT = "CMP_GT"
    CMP_GE = "CMP_GE"

    # Logical & unary
    LOGIC_AND = "LOGIC_AND"
    LOGIC_OR = "LOGIC_OR"
    UNOP_NEG = "UNOP_-"
    UNOP_NOT = "UNOP_NOT"

    # Collections
    LIST_NEW = "LIST_NEW"
    MAP_NEW = "MAP_NEW"
    INDEX_GET = "INDEX_GET"
    INDEX_SET = "INDEX_SET"

    # I/O
    PRINT = "PRINT"
    INPUT = "INPUT"


class OperandKind(str, Enum):
    TEMP = "TEMP"
    VAR = "VAR"
    LABEL = "LABEL"
    NULL = "NULL"
    CONST = "CONST"
    IDENT = "IDENT"


@dataclass(frozen=True, slots=True)
class TypedOperand:
    kind: OperandKind
    value: Any


@dataclass(frozen=True, slots=True)
class TypedInstruction:
    index: int
    op: IROpcode
    args: Tuple[TypedOperand, ...]
    target: Optional[TypedOperand]
    line: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "op": self.op.value,
            "target": {"kind": self.target.kind.value, "value": self.target.value} if self.target else None,
            "args": [{"kind": a.kind.value, "value": a.value} for a in self.args],
            "line": self.line,
        }


@dataclass(frozen=True, slots=True)
class VMFunction:
    name: str
    params: Tuple[str, ...]
    entry_ip: int  # Index of first instruction after FUNC_BEGIN
    end_ip: int  # Index of FUNC_END
    line: int
    top_level: bool


@dataclass(frozen=True, slots=True)
class RepeatLoopMeta:
    header_ip: int
    end_ip: int
    limit_operand: TypedOperand
    line: int


@dataclass(frozen=True, slots=True)
class RangeLoopMeta:
    decl_ip: int
    header_ip: int
    end_ip: int
    var_name: str
    end_operand: TypedOperand
    line: int


@dataclass
class VerifiedIRProgram:
    version: Optional[str]
    app_name: Optional[str]
    instructions: Tuple[TypedInstruction, ...]
    labels: Dict[str, int]
    functions: Dict[str, VMFunction]  # Top-level functions
    func_by_begin_ip: Dict[int, VMFunction]  # All functions indexed by FUNC_BEGIN ip
    start_ip: int
    repeat_loops: Dict[int, RepeatLoopMeta]  # header_ip -> meta
    range_loops_by_decl: Dict[int, RangeLoopMeta]  # decl_ip -> meta
    range_loops_by_header: Dict[int, RangeLoopMeta]  # header_ip -> meta
    range_loops_by_end: Dict[int, List[str]]  # end_ip -> list of var_names to restore
    continue_redirects: Dict[int, int]  # jmp_ip -> increment_ip


# Target requirement spec: "none" | "temp" | "var" | "temp_or_var"
_TARGET_RULES: Dict[IROpcode, str] = {
    IROpcode.HEADER: "none",
    IROpcode.APP: "none",
    IROpcode.LABEL: "none",
    IROpcode.JMP: "none",
    IROpcode.JMP_IF_FALSE: "none",
    IROpcode.HALT: "none",
    IROpcode.FUNC_BEGIN: "none",
    IROpcode.FUNC_END: "none",
    IROpcode.RET: "none",
    IROpcode.PRINT: "none",
    IROpcode.INDEX_SET: "none",
    IROpcode.DECL_STORE: "var",
    IROpcode.STORE: "var",
    IROpcode.ADD: "temp_or_var",
    IROpcode.INPUT: "temp_or_var",
    IROpcode.CALL: "temp",
    IROpcode.LOAD_CONST: "temp",
    IROpcode.LOAD: "temp",
    IROpcode.SUB: "temp",
    IROpcode.MUL: "temp",
    IROpcode.DIV: "temp",
    IROpcode.MOD: "temp",
    IROpcode.CMP_EQ: "temp",
    IROpcode.CMP_NE: "temp",
    IROpcode.CMP_LT: "temp",
    IROpcode.CMP_LE: "temp",
    IROpcode.CMP_GT: "temp",
    IROpcode.CMP_GE: "temp",
    IROpcode.LOGIC_AND: "temp",
    IROpcode.LOGIC_OR: "temp",
    IROpcode.UNOP_NEG: "temp",
    IROpcode.UNOP_NOT: "temp",
    IROpcode.LIST_NEW: "temp",
    IROpcode.MAP_NEW: "temp",
    IROpcode.INDEX_GET: "temp",
}

# (min_arity, max_arity) where max_arity=None means variadic
_ARITY_RULES: Dict[IROpcode, Tuple[int, Optional[int]]] = {
    IROpcode.HEADER: (1, 1),
    IROpcode.APP: (1, 1),
    IROpcode.LABEL: (1, 1),
    IROpcode.JMP: (1, 1),
    IROpcode.JMP_IF_FALSE: (2, 2),
    IROpcode.HALT: (0, 0),
    IROpcode.FUNC_BEGIN: (1, None),
    IROpcode.FUNC_END: (1, 1),
    IROpcode.CALL: (1, None),
    IROpcode.RET: (1, 1),
    IROpcode.LOAD_CONST: (1, 1),
    IROpcode.LOAD: (1, 1),
    IROpcode.DECL_STORE: (1, 1),
    IROpcode.STORE: (1, 1),
    IROpcode.ADD: (2, 2),
    IROpcode.SUB: (2, 2),
    IROpcode.MUL: (2, 2),
    IROpcode.DIV: (2, 2),
    IROpcode.MOD: (2, 2),
    IROpcode.CMP_EQ: (2, 2),
    IROpcode.CMP_NE: (2, 2),
    IROpcode.CMP_LT: (2, 2),
    IROpcode.CMP_LE: (2, 2),
    IROpcode.CMP_GT: (2, 2),
    IROpcode.CMP_GE: (2, 2),
    IROpcode.LOGIC_AND: (2, 2),
    IROpcode.LOGIC_OR: (2, 2),
    IROpcode.UNOP_NEG: (1, 1),
    IROpcode.UNOP_NOT: (1, 1),
    IROpcode.LIST_NEW: (0, None),
    IROpcode.MAP_NEW: (0, None),
    IROpcode.INDEX_GET: (2, 2),
    IROpcode.INDEX_SET: (3, 3),
    IROpcode.PRINT: (0, None),
    IROpcode.INPUT: (1, 1),
}

_OPCODE_BY_VALUE: Dict[str, IROpcode] = {op.value: op for op in IROpcode}


def _classify_value_operand(raw: Any, line: int, index: int) -> TypedOperand:
    if raw == "NULL":
        return TypedOperand(OperandKind.NULL, None)
    if isinstance(raw, str):
        if _TEMP_RE.match(raw):
            return TypedOperand(OperandKind.TEMP, raw)
        if _VAR_RE.match(raw):
            return TypedOperand(OperandKind.VAR, raw[1:])
        raise IRVerificationError(
            f"IR verification [#{index}]: invalid value operand {raw!r}.",
            line=line,
        )
    if raw is None or isinstance(raw, (bool, int, float)):
        return TypedOperand(OperandKind.CONST, raw)
    raise IRVerificationError(
        f"IR verification [#{index}]: unsupported operand type {type(raw).__name__}.",
        line=line,
    )


def _classify_target(raw: Optional[str], rule: str, op: IROpcode, line: int, index: int) -> Optional[TypedOperand]:
    if rule == "none":
        if raw is not None:
            raise IRVerificationError(
                f"IR verification [#{index}]: opcode {op.value} must not have a target (got {raw!r}).",
                line=line,
            )
        return None

    if not isinstance(raw, str):
        raise IRVerificationError(
            f"IR verification [#{index}]: opcode {op.value} requires a target operand.",
            line=line,
        )

    is_temp = bool(_TEMP_RE.match(raw))
    is_var = bool(_VAR_RE.match(raw))

    if rule == "temp" and not is_temp:
        raise IRVerificationError(
            f"IR verification [#{index}]: opcode {op.value} requires a temporary register target (got {raw!r}).",
            line=line,
        )
    if rule == "var" and not is_var:
        raise IRVerificationError(
            f"IR verification [#{index}]: opcode {op.value} requires a variable '$name' target (got {raw!r}).",
            line=line,
        )
    if rule == "temp_or_var" and not (is_temp or is_var):
        raise IRVerificationError(
            f"IR verification [#{index}]: opcode {op.value} requires a register or variable target (got {raw!r}).",
            line=line,
        )

    return TypedOperand(OperandKind.TEMP, raw) if is_temp else TypedOperand(OperandKind.VAR, raw[1:])


def _require_label(raw: Any, op: IROpcode, line: int, index: int) -> TypedOperand:
    if not isinstance(raw, str) or not _LABEL_RE.match(raw):
        raise IRVerificationError(
            f"IR verification [#{index}]: opcode {op.value} expects a valid label (got {raw!r}).",
            line=line,
        )
    return TypedOperand(OperandKind.LABEL, raw)


def _require_ident(raw: Any, op: IROpcode, line: int, index: int) -> TypedOperand:
    if not isinstance(raw, str) or not _IDENT_RE.match(raw):
        raise IRVerificationError(
            f"IR verification [#{index}]: opcode {op.value} expects an identifier (got {raw!r}).",
            line=line,
        )
    return TypedOperand(OperandKind.IDENT, raw)


def _require_callee(raw: Any, op: IROpcode, line: int, index: int) -> TypedOperand:
    if not isinstance(raw, str) or not _CALLEE_RE.match(raw):
        raise IRVerificationError(
            f"IR verification [#{index}]: opcode {op.value} expects a function name (got {raw!r}).",
            line=line,
        )
    return TypedOperand(OperandKind.IDENT, raw)


class IRVerifier:
    """Validates raw `IRInstruction` streams and produces a `VerifiedIRProgram`."""

    def verify(self, instructions: List[IRInstruction]) -> VerifiedIRProgram:
        if not instructions:
            raise IRVerificationError("IR verification: empty instruction stream.", line=1)

        typed: List[TypedInstruction] = []
        labels: Dict[str, int] = {}
        top_functions: Dict[str, VMFunction] = {}
        func_by_begin_ip: Dict[int, VMFunction] = {}
        func_stack: List[Tuple[str, Tuple[str, ...], int, int, bool]] = []
        version: Optional[str] = None
        app_name: Optional[str] = None
        has_halt = False
        seen_start = False

        for idx, ins in enumerate(instructions):
            line = ins.line if isinstance(ins.line, int) and ins.line >= 1 else 1
            op = _OPCODE_BY_VALUE.get(ins.op)
            if op is None:
                raise IRVerificationError(
                    f"IR verification [#{idx}]: unknown opcode {ins.op!r}.",
                    line=line,
                )

            raw_args = ins.args if isinstance(ins.args, list) else list(ins.args)
            min_a, max_a = _ARITY_RULES[op]
            if len(raw_args) < min_a or (max_a is not None and len(raw_args) > max_a):
                expected = f"{min_a}" if min_a == max_a else (f"at least {min_a}" if max_a is None else f"{min_a}..{max_a}")
                raise IRVerificationError(
                    f"IR verification [#{idx}]: opcode {op.value} expects {expected} operand(s), got {len(raw_args)}.",
                    line=line,
                )

            target = _classify_target(ins.target, _TARGET_RULES[op], op, line, idx)

            # Classify arguments according to opcode contract
            if op in (IROpcode.HEADER, IROpcode.APP):
                typed_args = (TypedOperand(OperandKind.CONST, raw_args[0]),)
                if op == IROpcode.HEADER:
                    version = str(raw_args[0])
                else:
                    app_name = str(raw_args[0])
            elif op == IROpcode.LOAD_CONST:
                val = raw_args[0]
                if val is not None and not isinstance(val, (bool, int, float, str)):
                    raise IRVerificationError(
                        f"IR verification [#{idx}]: LOAD_CONST expects a primitive literal.",
                        line=line,
                    )
                typed_args = (TypedOperand(OperandKind.CONST, val),)
            elif op == IROpcode.LABEL:
                lbl = _require_label(raw_args[0], op, line, idx)
                if lbl.value in labels:
                    raise IRVerificationError(
                        f"IR verification [#{idx}]: duplicate label '{lbl.value}'.",
                        line=line,
                    )
                labels[lbl.value] = idx
                if lbl.value == "L_START":
                    seen_start = True
                typed_args = (lbl,)
            elif op == IROpcode.JMP:
                typed_args = (_require_label(raw_args[0], op, line, idx),)
            elif op == IROpcode.JMP_IF_FALSE:
                cond_op = _classify_value_operand(raw_args[0], line, idx)
                lbl_op = _require_label(raw_args[1], op, line, idx)
                typed_args = (cond_op, lbl_op)
            elif op == IROpcode.HALT:
                has_halt = True
                typed_args = ()
            elif op == IROpcode.FUNC_BEGIN:
                fn_name = _require_ident(raw_args[0], op, line, idx)
                params: List[str] = []
                seen_params: Set[str] = set()
                arg_ops = [fn_name]
                for p in raw_args[1:]:
                    p_op = _require_ident(p, op, line, idx)
                    if p_op.value in seen_params:
                        raise IRVerificationError(
                            f"IR verification [#{idx}]: duplicate parameter '{p_op.value}' in function '{fn_name.value}'.",
                            line=line,
                        )
                    seen_params.add(p_op.value)
                    params.append(p_op.value)
                    arg_ops.append(p_op)
                is_top = not seen_start and len(func_stack) == 0
                func_stack.append((fn_name.value, tuple(params), idx, line, is_top))
                typed_args = tuple(arg_ops)
            elif op == IROpcode.FUNC_END:
                fn_name = _require_ident(raw_args[0], op, line, idx)
                if not func_stack:
                    raise IRVerificationError(
                        f"IR verification [#{idx}]: stray FUNC_END '{fn_name.value}' without matching FUNC_BEGIN.",
                        line=line,
                    )
                open_name, open_params, begin_ip, begin_line, is_top = func_stack.pop()
                if open_name != fn_name.value:
                    raise IRVerificationError(
                        f"IR verification [#{idx}]: FUNC_END '{fn_name.value}' does not match open FUNC_BEGIN '{open_name}'.",
                        line=line,
                    )
                vm_fn = VMFunction(
                    name=open_name,
                    params=open_params,
                    entry_ip=begin_ip + 1,
                    end_ip=idx,
                    line=begin_line,
                    top_level=is_top,
                )
                func_by_begin_ip[begin_ip] = vm_fn
                if is_top:
                    if open_name in top_functions:
                        raise IRVerificationError(
                            f"IR verification [#{begin_ip}]: duplicate top-level function '{open_name}'.",
                            line=begin_line,
                        )
                    top_functions[open_name] = vm_fn
                typed_args = (fn_name,)
            elif op == IROpcode.CALL:
                callee = _require_callee(raw_args[0], op, line, idx)
                call_args = [_classify_value_operand(a, line, idx) for a in raw_args[1:]]
                typed_args = (callee, *call_args)
            elif op == IROpcode.LOAD:
                var_op = _classify_value_operand(raw_args[0], line, idx)
                if var_op.kind != OperandKind.VAR:
                    raise IRVerificationError(
                        f"IR verification [#{idx}]: LOAD requires a '$name' variable operand (got {raw_args[0]!r}).",
                        line=line,
                    )
                typed_args = (var_op,)
            elif op == IROpcode.MAP_NEW:
                if len(raw_args) % 2 != 0:
                    raise IRVerificationError(
                        f"IR verification [#{idx}]: MAP_NEW requires an even number of key/value operands.",
                        line=line,
                    )
                typed_args = tuple(_classify_value_operand(a, line, idx) for a in raw_args)
            else:
                typed_args = tuple(_classify_value_operand(a, line, idx) for a in raw_args)

            typed.append(TypedInstruction(index=idx, op=op, args=typed_args, target=target, line=line))

        if func_stack:
            unclosed_name, _, begin_ip, begin_line, _ = func_stack[-1]
            raise IRVerificationError(
                f"IR verification [#{begin_ip}]: unclosed FUNC_BEGIN '{unclosed_name}' (missing FUNC_END).",
                line=begin_line,
            )

        if "L_START" not in labels:
            raise IRVerificationError("IR verification: missing required entry label 'L_START'.", line=1)

        if not has_halt:
            raise IRVerificationError("IR verification: missing required 'HALT' instruction.", line=1)

        # Pass 2: Verify every jump references an existing label
        for ins in typed:
            if ins.op == IROpcode.JMP:
                lbl_name = ins.args[0].value
                if lbl_name not in labels:
                    raise IRVerificationError(
                        f"IR verification [#{ins.index}]: jump to undefined label '{lbl_name}'.",
                        line=ins.line,
                    )
            elif ins.op == IROpcode.JMP_IF_FALSE:
                lbl_name = ins.args[1].value
                if lbl_name not in labels:
                    raise IRVerificationError(
                        f"IR verification [#{ins.index}]: conditional jump to undefined label '{lbl_name}'.",
                        line=ins.line,
                    )

        # Pass 3: Analyze REPEAT / REPEAT ... FROM ... TO loop structures for
        # bounds checks, range-var restoration, and CONTINUE increment redirects.
        repeat_loops: Dict[int, RepeatLoopMeta] = {}
        range_loops_by_decl: Dict[int, RangeLoopMeta] = {}
        range_loops_by_header: Dict[int, RangeLoopMeta] = {}
        range_loops_by_end: Dict[int, List[str]] = {}
        continue_redirects: Dict[int, int] = {}

        n = len(typed)
        for idx, ins in enumerate(typed):
            if ins.op != IROpcode.LABEL:
                continue
            lbl_name = ins.args[0].value
            if lbl_name.startswith("L_LOOP_") and idx + 2 < n:
                cmp_ins = typed[idx + 1]
                jif_ins = typed[idx + 2]
                if cmp_ins.op == IROpcode.CMP_LT and jif_ins.op == IROpcode.JMP_IF_FALSE:
                    end_ip = labels[jif_ins.args[1].value]
                    repeat_loops[idx] = RepeatLoopMeta(
                        header_ip=idx,
                        end_ip=end_ip,
                        limit_operand=cmp_ins.args[1],
                        line=ins.line,
                    )
                    # Redirect internal CONTINUE jumps to the loop increment instruction
                    if end_ip >= idx + 5:
                        back_ins = typed[end_ip - 1]
                        inc_ins = typed[end_ip - 2]
                        if (
                            back_ins.op == IROpcode.JMP
                            and back_ins.args[0].value == lbl_name
                            and inc_ins.op == IROpcode.ADD
                            and inc_ins.target == cmp_ins.args[0]
                        ):
                            for body_ip in range(idx + 3, end_ip - 2):
                                b_ins = typed[body_ip]
                                if b_ins.op == IROpcode.JMP and b_ins.args[0].value == lbl_name:
                                    continue_redirects[body_ip] = end_ip - 2
            elif lbl_name.startswith("L_RANGE_") and idx >= 1 and idx + 2 < n:
                decl_ins = typed[idx - 1]
                cmp_ins = typed[idx + 1]
                jif_ins = typed[idx + 2]
                if (
                    decl_ins.op == IROpcode.DECL_STORE
                    and decl_ins.target is not None
                    and cmp_ins.op == IROpcode.CMP_LE
                    and jif_ins.op == IROpcode.JMP_IF_FALSE
                ):
                    end_ip = labels[jif_ins.args[1].value]
                    var_name = decl_ins.target.value
                    meta = RangeLoopMeta(
                        decl_ip=idx - 1,
                        header_ip=idx,
                        end_ip=end_ip,
                        var_name=var_name,
                        end_operand=cmp_ins.args[1],
                        line=ins.line,
                    )
                    range_loops_by_decl[idx - 1] = meta
                    range_loops_by_header[idx] = meta
                    range_loops_by_end.setdefault(end_ip, []).append(var_name)
                    if end_ip >= idx + 5:
                        back_ins = typed[end_ip - 1]
                        inc_ins = typed[end_ip - 2]
                        if (
                            back_ins.op == IROpcode.JMP
                            and back_ins.args[0].value == lbl_name
                            and inc_ins.op == IROpcode.ADD
                            and inc_ins.target is not None
                            and inc_ins.target.kind == OperandKind.VAR
                            and inc_ins.target.value == var_name
                        ):
                            for body_ip in range(idx + 3, end_ip - 2):
                                b_ins = typed[body_ip]
                                if b_ins.op == IROpcode.JMP and b_ins.args[0].value == lbl_name:
                                    continue_redirects[body_ip] = end_ip - 2

        return VerifiedIRProgram(
            version=version,
            app_name=app_name,
            instructions=tuple(typed),
            labels=labels,
            functions=top_functions,
            func_by_begin_ip=func_by_begin_ip,
            start_ip=labels["L_START"],
            repeat_loops=repeat_loops,
            range_loops_by_decl=range_loops_by_decl,
            range_loops_by_header=range_loops_by_header,
            range_loops_by_end=range_loops_by_end,
            continue_redirects=continue_redirects,
        )


@dataclass
class _VMClosure:
    fn: VMFunction
    parent: Optional["VMFrame"]


@dataclass
class VMFrame:
    fn_name: str
    return_ip: int
    return_target: Optional[TypedOperand]
    parent: Optional["VMFrame"] = None
    temps: Dict[str, Any] = field(default_factory=dict)
    locals: Dict[str, Any] = field(default_factory=dict)
    loop_counts: Dict[int, int] = field(default_factory=dict)
    saved_range_vars: Dict[str, List[Tuple[bool, Any]]] = field(default_factory=dict)

    def get_var(self, name: str, line: int) -> Any:
        cur: Optional[VMFrame] = self
        while cur is not None:
            if name in cur.locals:
                return cur.locals[name]
            cur = cur.parent
        raise DPLRuntimeError(f"Undeclared variable '{name}'.", line=line, column=1)

    def set_var(self, name: str, value: Any, line: int) -> None:
        cur: Optional[VMFrame] = self
        while cur is not None:
            if name in cur.locals:
                cur.locals[name] = value
                return
            cur = cur.parent
        raise DPLRuntimeError(f"Undeclared variable '{name}'.", line=line, column=1)


def _vm_type_name(val: Any) -> str:
    if isinstance(val, _VMClosure):
        return "FUNCTION"
    return _type_name(val)


class DPLVirtualMachine:
    """Register-based Virtual Machine executing verified DPL Three-Address IR."""

    def __init__(
        self,
        inputs: Optional[List[str]] = None,
        max_steps: int = DEFAULT_VM_MAX_STEPS,
        max_loop_iterations: int = MAX_LOOP_ITERATIONS,
        max_call_depth: int = MAX_CALL_DEPTH,
        max_output_lines: int = MAX_OUTPUT_LINES,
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
        self.max_output_lines = max_output_lines
        self.max_string_len = max_string_len
        self.max_collection_items = max_collection_items
        self.max_output_chars = max_output_chars
        self.ai_client = ai_client
        self.stdlib = stdlib if stdlib is not None else StdlibRuntime(
            max_string_len=max_string_len,
            max_collection_items=max_collection_items,
        )

    def run(self, program: VerifiedIRProgram) -> Dict[str, Any]:
        instructions = program.instructions
        labels = program.labels
        n = len(instructions)

        global_frame = VMFrame(fn_name="<global>", return_ip=-1, return_target=None)
        for fn_name, vm_fn in program.functions.items():
            global_frame.locals[fn_name] = _VMClosure(fn=vm_fn, parent=global_frame)

        start_frame = VMFrame(fn_name="<start>", return_ip=-1, return_target=None, parent=global_frame)
        frames: List[VMFrame] = [start_frame]
        ip = program.start_ip
        prev_ip = -1

        while 0 <= ip < n:
            ins = instructions[ip]
            self.steps += 1
            if self.steps > self.max_steps:
                raise DPLRuntimeError(
                    f"Execution step limit ({self.max_steps:,}) exceeded.",
                    line=ins.line,
                    column=1,
                    hint="Check for deeply nested loops or infinite recursion.",
                )

            frame = frames[-1]
            op = ins.op
            next_ip = ip + 1

            # --- Metadata & Labels ---
            if op in (IROpcode.HEADER, IROpcode.APP):
                pass
            elif op == IROpcode.LABEL:
                # Reset per-loop counter on fresh forward entry into a loop header
                if prev_ip < ip:
                    if ip in frame.loop_counts:
                        frame.loop_counts[ip] = 0
                    # Validate REPEAT count on initial entry
                    rep_meta = program.repeat_loops.get(ip)
                    if rep_meta is not None:
                        raw_count = self._read_operand(rep_meta.limit_operand, frame, rep_meta.line)
                        if not _is_number(raw_count):
                            raise DPLRuntimeError(
                                f"REPEAT count must be a NUMBER, got {_vm_type_name(raw_count)}.",
                                line=rep_meta.line,
                                column=1,
                            )
                        if isinstance(raw_count, float) and not raw_count.is_integer():
                            raise DPLRuntimeError(
                                f"REPEAT count must be a whole integer, got {raw_count}.",
                                line=rep_meta.line,
                                column=1,
                            )
                        count = int(raw_count)
                        if count < 0:
                            raise DPLRuntimeError(
                                f"REPEAT count cannot be negative ({count}).",
                                line=rep_meta.line,
                                column=1,
                            )
                        if count > self.max_loop_iterations:
                            raise DPLRuntimeError(
                                f"REPEAT count ({count:,}) exceeds sandbox limit of {self.max_loop_iterations:,}.",
                                line=rep_meta.line,
                                column=1,
                            )
                    # Validate REPEAT ... FROM ... TO bounds on initial entry
                    rng_meta = program.range_loops_by_header.get(ip)
                    if rng_meta is not None:
                        start_v = frame.locals.get(rng_meta.var_name)
                        end_v = self._read_operand(rng_meta.end_operand, frame, rng_meta.line)
                        if not _is_number(start_v) or not _is_number(end_v):
                            raise DPLRuntimeError(
                                "REPEAT range bounds (FROM / TO) must be NUMBER values.",
                                line=rng_meta.line,
                                column=1,
                            )
                        start_i, end_i = int(start_v), int(end_v)
                        frame.locals[rng_meta.var_name] = start_i
                        total = (end_i - start_i + 1) if end_i >= start_i else 0
                        if total > self.max_loop_iterations:
                            raise DPLRuntimeError(
                                f"REPEAT range ({total:,} iterations) exceeds sandbox limit of {self.max_loop_iterations:,}.",
                                line=rng_meta.line,
                                column=1,
                            )
                # Restore saved range variables when exiting a REPEAT ... FROM ... TO loop
                restore_vars = program.range_loops_by_end.get(ip)
                if restore_vars:
                    for vname in restore_vars:
                        stack = frame.saved_range_vars.get(vname)
                        if stack:
                            existed, old_val = stack.pop()
                            if existed:
                                frame.locals[vname] = old_val
                            else:
                                frame.locals.pop(vname, None)

            elif op == IROpcode.HALT:
                break

            # --- Jumps & Loops ---
            elif op == IROpcode.JMP:
                # Register nested FUNC closure if jumping over a FUNC_BEGIN block
                lbl_name = ins.args[0].value
                if lbl_name.startswith("L_SKIPFUNC_") and ip + 1 in program.func_by_begin_ip:
                    nested_fn = program.func_by_begin_ip[ip + 1]
                    frame.locals[nested_fn.name] = _VMClosure(fn=nested_fn, parent=frame)

                redirect = program.continue_redirects.get(ip)
                target_ip = redirect if redirect is not None else labels[lbl_name]
                if target_ip <= ip:
                    self._check_loop_backedge(frame, target_ip, ins.line)
                next_ip = target_ip

            elif op == IROpcode.JMP_IF_FALSE:
                cond_val = self._read_operand(ins.args[0], frame, ins.line)
                if not _is_truthy(cond_val):
                    target_ip = labels[ins.args[1].value]
                    if target_ip <= ip:
                        self._check_loop_backedge(frame, target_ip, ins.line)
                    next_ip = target_ip

            # --- Data & Variables ---
            elif op == IROpcode.LOAD_CONST:
                self._write_target(ins.target, ins.args[0].value, frame, ins.line)

            elif op == IROpcode.LOAD:
                val = frame.get_var(ins.args[0].value, ins.line)
                self._write_target(ins.target, val, frame, ins.line)

            elif op == IROpcode.DECL_STORE:
                assert ins.target is not None
                var_name = ins.target.value
                # Save prior outer value if this DECL_STORE initiates a REPEAT range loop
                if ip in program.range_loops_by_decl:
                    existed = var_name in frame.locals
                    old_val = frame.locals.get(var_name, _MISSING)
                    frame.saved_range_vars.setdefault(var_name, []).append((existed, old_val))
                val = self._read_operand(ins.args[0], frame, ins.line)
                frame.locals[var_name] = val

            elif op == IROpcode.STORE:
                assert ins.target is not None
                val = self._read_operand(ins.args[0], frame, ins.line)
                frame.set_var(ins.target.value, val, ins.line)

            # --- Arithmetic ---
            elif op == IROpcode.ADD:
                left = self._read_operand(ins.args[0], frame, ins.line)
                right = self._read_operand(ins.args[1], frame, ins.line)
                if _is_number(left) and _is_number(right):
                    res: Any = left + right
                elif isinstance(left, str) or isinstance(right, str):
                    combined = _format_value(left) + _format_value(right)
                    if len(combined) > self.max_string_len:
                        raise DPLRuntimeError(
                            f"String concatenation exceeds maximum length of {self.max_string_len} characters.",
                            line=ins.line,
                            column=1,
                        )
                    res = combined
                else:
                    raise DPLRuntimeError(
                        f"Operator '+' cannot combine {_vm_type_name(left)} and {_vm_type_name(right)}.",
                        line=ins.line,
                        column=1,
                    )
                self._write_target(ins.target, res, frame, ins.line)

            elif op == IROpcode.SUB:
                left, right = self._read_number_pair("-", ins, frame)
                self._write_target(ins.target, left - right, frame, ins.line)

            elif op == IROpcode.MUL:
                left, right = self._read_number_pair("*", ins, frame)
                self._write_target(ins.target, left * right, frame, ins.line)

            elif op == IROpcode.DIV:
                left, right = self._read_number_pair("/", ins, frame)
                if right == 0:
                    raise DPLRuntimeError(
                        "Division by zero.",
                        line=ins.line,
                        column=1,
                        hint="Guard division with an IF divisor != 0 check.",
                    )
                quot = left / right
                self._write_target(ins.target, int(quot) if quot.is_integer() else quot, frame, ins.line)

            elif op == IROpcode.MOD:
                left, right = self._read_number_pair("%", ins, frame)
                if right == 0:
                    raise DPLRuntimeError("Modulo by zero.", line=ins.line, column=1)
                self._write_target(ins.target, left % right, frame, ins.line)

            # --- Comparisons ---
            elif op == IROpcode.CMP_EQ:
                left = self._read_operand(ins.args[0], frame, ins.line)
                right = self._read_operand(ins.args[1], frame, ins.line)
                eq = (left == right) if (_is_number(left) and _is_number(right)) else (type(left) is type(right) and left == right)
                self._write_target(ins.target, eq, frame, ins.line)

            elif op == IROpcode.CMP_NE:
                left = self._read_operand(ins.args[0], frame, ins.line)
                right = self._read_operand(ins.args[1], frame, ins.line)
                ne = (left != right) if (_is_number(left) and _is_number(right)) else not (type(left) is type(right) and left == right)
                self._write_target(ins.target, ne, frame, ins.line)

            elif op in (IROpcode.CMP_LT, IROpcode.CMP_LE, IROpcode.CMP_GT, IROpcode.CMP_GE):
                left = self._read_operand(ins.args[0], frame, ins.line)
                right = self._read_operand(ins.args[1], frame, ins.line)
                sym = {
                    IROpcode.CMP_LT: "<",
                    IROpcode.CMP_LE: "<=",
                    IROpcode.CMP_GT: ">",
                    IROpcode.CMP_GE: ">=",
                }[op]
                if (_is_number(left) and _is_number(right)) or (isinstance(left, str) and isinstance(right, str)):
                    if op == IROpcode.CMP_LT:
                        cmp_res = left < right
                    elif op == IROpcode.CMP_LE:
                        cmp_res = left <= right
                    elif op == IROpcode.CMP_GT:
                        cmp_res = left > right
                    else:
                        cmp_res = left >= right
                    self._write_target(ins.target, cmp_res, frame, ins.line)
                else:
                    raise DPLRuntimeError(
                        f"Operator '{sym}' cannot compare {_vm_type_name(left)} and {_vm_type_name(right)}.",
                        line=ins.line,
                        column=1,
                    )

            # --- Logical & Unary ---
            elif op == IROpcode.LOGIC_AND:
                left = self._read_operand(ins.args[0], frame, ins.line)
                right = self._read_operand(ins.args[1], frame, ins.line)
                self._write_target(ins.target, _is_truthy(left) and _is_truthy(right), frame, ins.line)

            elif op == IROpcode.LOGIC_OR:
                left = self._read_operand(ins.args[0], frame, ins.line)
                right = self._read_operand(ins.args[1], frame, ins.line)
                self._write_target(ins.target, _is_truthy(left) or _is_truthy(right), frame, ins.line)

            elif op == IROpcode.UNOP_NEG:
                val = self._read_operand(ins.args[0], frame, ins.line)
                if not _is_number(val):
                    raise DPLRuntimeError(
                        f"Unary '-' requires a NUMBER operand, got {_vm_type_name(val)}.",
                        line=ins.line,
                        column=1,
                    )
                self._write_target(ins.target, -val, frame, ins.line)

            elif op == IROpcode.UNOP_NOT:
                val = self._read_operand(ins.args[0], frame, ins.line)
                self._write_target(ins.target, not _is_truthy(val), frame, ins.line)

            # --- Collections ---
            elif op == IROpcode.LIST_NEW:
                items = [self._read_operand(a, frame, ins.line) for a in ins.args]
                if items:
                    self._charge_items(len(items), ins.line)
                self._write_target(ins.target, items, frame, ins.line)

            elif op == IROpcode.MAP_NEW:
                result_map: Dict[str, Any] = {}
                pair_count = len(ins.args) // 2
                if pair_count:
                    self._charge_items(pair_count, ins.line)
                for i in range(0, len(ins.args), 2):
                    k_val = _format_value(self._read_operand(ins.args[i], frame, ins.line))
                    v_val = self._read_operand(ins.args[i + 1], frame, ins.line)
                    result_map[k_val] = v_val
                self._write_target(ins.target, result_map, frame, ins.line)

            elif op == IROpcode.INDEX_GET:
                tgt = self._read_operand(ins.args[0], frame, ins.line)
                idx_val = self._read_operand(ins.args[1], frame, ins.line)
                if isinstance(tgt, list):
                    if not _is_number(idx_val) or (isinstance(idx_val, float) and not idx_val.is_integer()):
                        raise DPLRuntimeError("LIST index must be an integer.", line=ins.line, column=1)
                    i = int(idx_val)
                    if i < 0 or i >= len(tgt):
                        raise DPLRuntimeError(f"LIST index {i} out of bounds (len {len(tgt)}).", line=ins.line, column=1)
                    self._write_target(ins.target, tgt[i], frame, ins.line)
                elif isinstance(tgt, dict):
                    self._write_target(ins.target, tgt.get(_format_value(idx_val), None), frame, ins.line)
                elif isinstance(tgt, str):
                    if not _is_number(idx_val) or (isinstance(idx_val, float) and not idx_val.is_integer()):
                        raise DPLRuntimeError("STRING index must be an integer.", line=ins.line, column=1)
                    i = int(idx_val)
                    self._write_target(ins.target, tgt[i] if 0 <= i < len(tgt) else "", frame, ins.line)
                else:
                    raise DPLRuntimeError(f"Cannot index into {_vm_type_name(tgt)}.", line=ins.line, column=1)

            elif op == IROpcode.INDEX_SET:
                tgt = self._read_operand(ins.args[0], frame, ins.line)
                idx_val = self._read_operand(ins.args[1], frame, ins.line)
                val = self._read_operand(ins.args[2], frame, ins.line)
                if isinstance(tgt, list):
                    if not _is_number(idx_val) or (isinstance(idx_val, float) and not idx_val.is_integer()):
                        raise DPLRuntimeError("LIST index must be an integer.", line=ins.line, column=1)
                    i = int(idx_val)
                    if i < 0 or i >= len(tgt):
                        raise DPLRuntimeError(f"LIST index {i} out of bounds (len {len(tgt)}).", line=ins.line, column=1)
                    tgt[i] = val
                elif isinstance(tgt, dict):
                    key = _format_value(idx_val)
                    if key not in tgt:
                        self._charge_items(1, ins.line)
                    tgt[key] = val
                else:
                    raise DPLRuntimeError(f"Cannot assign by index on {_vm_type_name(tgt)}.", line=ins.line, column=1)

            # --- I/O ---
            elif op == IROpcode.PRINT:
                rendered = " ".join(
                    _format_value(self._read_operand(a, frame, ins.line)) for a in ins.args
                )
                self._emit_output(rendered, ins.line)

            elif op == IROpcode.INPUT:
                prompt_op = ins.args[0]
                prompt_val = None if prompt_op.kind == OperandKind.NULL else self._read_operand(prompt_op, frame, ins.line)
                raw = self._read_input(prompt_val, ins.line)
                assert ins.target is not None
                if ins.target.kind == OperandKind.VAR:
                    frame.locals[ins.target.value] = raw
                else:
                    frame.temps[ins.target.value] = raw

            # --- Functions ---
            elif op == IROpcode.CALL:
                callee_name = ins.args[0].value
                arg_vals = [self._read_operand(a, frame, ins.line) for a in ins.args[1:]]
                if callee_name.startswith("AI."):
                    client = self.ai_client if self.ai_client is not None else DPLAIClient(handler=None)
                    ai_res = client.invoke(callee_name, arg_vals, line=ins.line, column=1)
                    self._write_target(ins.target, ai_res, frame, ins.line)
                    prev_ip = ip
                    ip = next_ip
                    continue
                if "." in callee_name:
                    std_res = self.stdlib.invoke(callee_name, arg_vals, line=ins.line, column=1)
                    self._write_target(ins.target, std_res, frame, ins.line)
                    prev_ip = ip
                    ip = next_ip
                    continue
                handled, builtin_res = self._try_builtin(callee_name, arg_vals, ins.line)
                if handled:
                    self._write_target(ins.target, builtin_res, frame, ins.line)
                else:
                    fn_obj = frame.get_var(callee_name, ins.line)
                    if not isinstance(fn_obj, _VMClosure):
                        raise DPLRuntimeError(f"'{callee_name}' is not callable.", line=ins.line, column=1)
                    if len(arg_vals) != len(fn_obj.fn.params):
                        raise DPLRuntimeError(
                            f"Function '{callee_name}' expects {len(fn_obj.fn.params)} argument(s), got {len(arg_vals)}.",
                            line=ins.line,
                            column=1,
                        )
                    # Call depth counts active user function frames (excluding start_frame)
                    if len(frames) - 1 >= self.max_call_depth:
                        raise DPLRuntimeError(
                            f"Maximum call stack depth ({self.max_call_depth}) exceeded while calling '{callee_name}'.",
                            line=ins.line,
                            column=1,
                            hint="Verify recursive functions have a valid base case.",
                        )
                    new_frame = VMFrame(
                        fn_name=callee_name,
                        return_ip=ip + 1,
                        return_target=ins.target,
                        parent=fn_obj.parent,
                    )
                    for p_name, a_val in zip(fn_obj.fn.params, arg_vals):
                        new_frame.locals[p_name] = a_val
                    frames.append(new_frame)
                    next_ip = fn_obj.fn.entry_ip

            elif op == IROpcode.RET:
                ret_val = self._read_operand(ins.args[0], frame, ins.line)
                if len(frames) <= 1:
                    raise DPLRuntimeError("RETURN executed outside of a function.", line=ins.line, column=1)
                popped = frames.pop()
                caller = frames[-1]
                if popped.return_target is not None:
                    self._write_target(popped.return_target, ret_val, caller, ins.line)
                next_ip = popped.return_ip

            elif op in (IROpcode.FUNC_BEGIN, IROpcode.FUNC_END):
                raise DPLRuntimeError(
                    f"Unexpected execution of {op.value} boundary instruction.",
                    line=ins.line,
                    column=1,
                )

            prev_ip = ip
            ip = next_ip

        variables = [
            {
                "name": name,
                "type": _vm_type_name(val),
                "value": _format_value(val),
            }
            for name, val in start_frame.locals.items()
            if not isinstance(val, _VMClosure)
        ]

        return {
            "appName": program.app_name,
            "version": program.version,
            "output": self.output,
            "steps": self.steps,
            "inputsConsumed": self.input_index,
            "variables": variables,
        }

    # --- Helpers ---

    def _read_operand(self, op: TypedOperand, frame: VMFrame, line: int) -> Any:
        kind = op.kind
        if kind == OperandKind.TEMP:
            if op.value not in frame.temps:
                raise DPLRuntimeError(f"Uninitialized IR register '{op.value}'.", line=line, column=1)
            return frame.temps[op.value]
        if kind == OperandKind.VAR:
            return frame.get_var(op.value, line)
        if kind == OperandKind.CONST:
            return op.value
        if kind == OperandKind.NULL:
            return None
        raise DPLRuntimeError(f"Invalid value operand kind '{kind.value}'.", line=line, column=1)

    @staticmethod
    def _write_target(target: Optional[TypedOperand], value: Any, frame: VMFrame, line: int) -> None:
        if target is None:
            return
        if target.kind == OperandKind.TEMP:
            frame.temps[target.value] = value
        elif target.kind == OperandKind.VAR:
            frame.set_var(target.value, value, line)

    def _read_number_pair(self, sym: str, ins: TypedInstruction, frame: VMFrame) -> Tuple[Any, Any]:
        left = self._read_operand(ins.args[0], frame, ins.line)
        right = self._read_operand(ins.args[1], frame, ins.line)
        if not (_is_number(left) and _is_number(right)):
            raise DPLRuntimeError(
                f"Operator '{sym}' requires NUMBER operands, got {_vm_type_name(left)} and {_vm_type_name(right)}.",
                line=ins.line,
                column=1,
            )
        return left, right

    def _check_loop_backedge(self, frame: VMFrame, header_ip: int, line: int) -> None:
        count = frame.loop_counts.get(header_ip, 0) + 1
        frame.loop_counts[header_ip] = count
        if count > self.max_loop_iterations:
            raise DPLRuntimeError(
                f"Loop exceeded sandbox limit of {self.max_loop_iterations:,} iterations.",
                line=line,
                column=1,
            )

    def _emit_output(self, text: str, line: int) -> None:
        if len(self.output) >= self.max_output_lines:
            raise DPLRuntimeError(
                f"Output line limit ({self.max_output_lines:,}) exceeded.",
                line=line,
                column=1,
            )
        self.output_chars += len(text)
        if self.output_chars > self.max_output_chars:
            raise DPLRuntimeError(
                f"Output size limit ({self.max_output_chars:,} chars) exceeded.",
                line=line,
                column=1,
            )
        self.output.append(text)

    def _charge_items(self, count: int, line: int) -> None:
        self.collection_items += count
        if self.collection_items > self.max_collection_items:
            raise DPLRuntimeError(
                f"Memory allocation limit ({self.max_collection_items:,} collection items) exceeded.",
                line=line,
                column=1,
            )

    def _read_input(self, prompt_val: Optional[Any], line: int) -> str:
        if prompt_val is not None:
            self._emit_output(_format_value(prompt_val), line)
        if self.input_index < len(self.inputs):
            raw = str(self.inputs[self.input_index])
            self.input_index += 1
            return raw[: self.max_string_len]
        raise DPLRuntimeError(
            "Program requested INPUT, but no input value was provided.",
            line=line,
            column=1,
            hint="Enter one line per INPUT statement in the Program Input box before clicking Run.",
        )

    def _try_builtin(self, name: str, args: List[Any], line: int) -> Tuple[bool, Any]:
        if name == "LEN":
            if len(args) != 1 or not isinstance(args[0], (str, list, dict)):
                got = _vm_type_name(args[0]) if args else "NONE"
                raise DPLRuntimeError(
                    f"LEN() expects a STRING, LIST, or MAP argument, got {got}.",
                    line=line,
                    column=1,
                )
            return True, len(args[0])
        if name == "PUSH":
            if len(args) != 2 or not isinstance(args[0], list):
                got = _vm_type_name(args[0]) if args else "NONE"
                raise DPLRuntimeError(f"PUSH() expects a LIST, got {got}.", line=line, column=1)
            self._charge_items(1, line)
            args[0].append(args[1])
            return True, len(args[0])
        if name == "POP":
            if len(args) != 1 or not isinstance(args[0], list):
                got = _vm_type_name(args[0]) if args else "NONE"
                raise DPLRuntimeError(f"POP() expects a LIST, got {got}.", line=line, column=1)
            if len(args[0]) == 0:
                raise DPLRuntimeError("POP() called on an empty LIST.", line=line, column=1)
            return True, args[0].pop()
        if name == "KEYS":
            if len(args) != 1 or not isinstance(args[0], dict):
                got = _vm_type_name(args[0]) if args else "NONE"
                raise DPLRuntimeError(f"KEYS() expects a MAP, got {got}.", line=line, column=1)
            return True, list(args[0].keys())
        if name == "HAS":
            if len(args) != 2 or not isinstance(args[0], dict):
                got = _vm_type_name(args[0]) if args else "NONE"
                raise DPLRuntimeError(f"HAS() expects a MAP, got {got}.", line=line, column=1)
            return True, _format_value(args[1]) in args[0]
        if name == "CHAR_AT":
            if len(args) != 2 or not isinstance(args[0], str) or not _is_number(args[1]):
                raise DPLRuntimeError("CHAR_AT() expects (STRING, NUMBER).", line=line, column=1)
            idx = int(args[1])
            return True, args[0][idx] if 0 <= idx < len(args[0]) else ""
        if name == "SUBSTR":
            if len(args) != 3 or not isinstance(args[0], str) or not _is_number(args[1]) or not _is_number(args[2]):
                raise DPLRuntimeError("SUBSTR() expects (STRING, NUMBER, NUMBER).", line=line, column=1)
            return True, args[0][max(0, int(args[1])) : max(0, int(args[2]))]
        if name == "STR_FIND":
            if len(args) != 2 or not isinstance(args[0], str) or not isinstance(args[1], str):
                raise DPLRuntimeError("STR_FIND() expects (STRING, STRING).", line=line, column=1)
            return True, args[0].find(args[1])
        if name == "JOIN":
            if len(args) != 2 or not isinstance(args[0], list) or not isinstance(args[1], str):
                raise DPLRuntimeError("JOIN() expects (LIST, STRING).", line=line, column=1)
            joined = args[1].join(_format_value(v) for v in args[0])
            if len(joined) > self.max_string_len:
                raise DPLRuntimeError("JOIN() result exceeds maximum string length.", line=line, column=1)
            return True, joined
        if name == "SPLIT":
            if len(args) != 2 or not isinstance(args[0], str) or not isinstance(args[1], str):
                raise DPLRuntimeError("SPLIT() expects (STRING, STRING).", line=line, column=1)
            return True, args[0].split(args[1]) if args[1] != "" else list(args[0])
        if name == "IS_ALPHA":
            return True, len(args) == 1 and isinstance(args[0], str) and len(args[0]) > 0 and args[0].isalpha()
        if name == "IS_DIGIT":
            return True, len(args) == 1 and isinstance(args[0], str) and len(args[0]) > 0 and args[0].isdigit()
        if name == "IS_ALNUM":
            return True, len(args) == 1 and isinstance(args[0], str) and len(args[0]) > 0 and args[0].isalnum()
        if name == "ORD":
            if len(args) != 1 or not isinstance(args[0], str) or len(args[0]) != 1:
                raise DPLRuntimeError("ORD() expects a single-character STRING.", line=line, column=1)
            return True, ord(args[0])
        if name == "CHR":
            if len(args) != 1 or not _is_number(args[0]):
                raise DPLRuntimeError("CHR() expects a NUMBER.", line=line, column=1)
            return True, chr(int(args[0]))
        if name == "JSON_STR":
            if len(args) != 1:
                raise DPLRuntimeError("JSON_STR() expects 1 argument.", line=line, column=1)
            serialized = json.dumps(args[0], ensure_ascii=False, separators=(",", ":"))
            if len(serialized) > self.max_string_len:
                raise DPLRuntimeError("JSON_STR() result exceeds maximum string length.", line=line, column=1)
            return True, serialized
        if name == "TO_NUM":
            if len(args) != 1:
                raise DPLRuntimeError("TO_NUM() expects 1 argument.", line=line, column=1)
            val = args[0]
            if _is_number(val):
                return True, val
            if isinstance(val, bool):
                return True, 1 if val else 0
            if isinstance(val, str):
                stripped = val.strip()
                try:
                    return True, float(stripped) if "." in stripped else int(stripped)
                except ValueError:
                    raise DPLRuntimeError(
                        f"TO_NUM() could not convert string {val!r} to a NUMBER.",
                        line=line,
                        column=1,
                    )
            raise DPLRuntimeError(
                f"TO_NUM() cannot convert {_vm_type_name(val)} to NUMBER.",
                line=line,
                column=1,
            )
        if name == "TO_STR":
            if len(args) != 1:
                raise DPLRuntimeError("TO_STR() expects 1 argument.", line=line, column=1)
            return True, _format_value(args[0])
        if name == "TYPE":
            if len(args) != 1:
                raise DPLRuntimeError("TYPE() expects 1 argument.", line=line, column=1)
            return True, _vm_type_name(args[0])
        if name == "ABS":
            if len(args) != 1 or not _is_number(args[0]):
                got = _vm_type_name(args[0]) if args else "NONE"
                raise DPLRuntimeError(f"ABS() expects a NUMBER, got {got}.", line=line, column=1)
            return True, abs(args[0])
        if name == "ROUND":
            if len(args) not in (1, 2) or not _is_number(args[0]):
                got = _vm_type_name(args[0]) if args else "NONE"
                raise DPLRuntimeError(f"ROUND() expects a NUMBER, got {got}.", line=line, column=1)
            if len(args) == 2:
                if not _is_number(args[1]):
                    raise DPLRuntimeError("ROUND() precision must be a NUMBER.", line=line, column=1)
                return True, round(args[0], int(args[1]))
            return True, round(args[0])

        return False, None


def verify_and_run_ir(
    instructions: List[IRInstruction],
    inputs: Optional[List[str]] = None,
    **vm_kwargs: Any,
) -> Dict[str, Any]:
    """Convenience helper to verify raw IR instructions and run them on the VM."""
    verified = IRVerifier().verify(instructions)
    vm = DPLVirtualMachine(inputs=inputs, **vm_kwargs)
    return vm.run(verified)
