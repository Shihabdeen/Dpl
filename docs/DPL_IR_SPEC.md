# DPL Three-Address Intermediate Representation (IR) Specification

Version: `0.1 / 0.2` (Native VM Phase 2)  
Producer: `dpl/ir.py` (`IRGenerator`) and `dpl/selfhost/ir.dpl`  
Verifier & Runtime: `dpl/vm.py` (`IRVerifier`, `DPLVirtualMachine`)

---

## 1. Execution Model

DPL IR is a linear, target-independent, three-address instruction stream. Each instruction has the shape:

```text
(index: int, op: IROpcode, target: Optional[TypedOperand], args: List[TypedOperand], line: int)
```

* **`index`**: Zero-based instruction offset used as the program counter (`ip`).
* **`op`**: One of the 35 canonical opcodes defined below.
* **`target`**: Optional destination register (`tN`) or variable (`$name`).
* **`args`**: Zero or more typed operands.
* **`line`**: 1-based source line number for runtime and verification diagnostics.

The VM executes inside a stack of call frames (`VMFrame`). Each frame holds:

* A private temporary register file (`t0`, `t1`, ...).
* A lexical variable map (`$name -> value`) with an optional parent pointer for nested function closures.
* A return instruction pointer (`return_ip`) and caller destination register (`return_target`).
* Per-loop-header iteration counters enforcing `max_loop_iterations`.

Execution starts at label `L_START` and terminates at `HALT`.

---

## 2. Operand Kinds

| Kind | Syntax / Python Value | Meaning |
| --- | --- | --- |
| `TEMP` | `"t0"`, `"t1"`, ... (`t` + digits) | Frame-local virtual register |
| `VAR` | `"$name"` (`$` + identifier) | Named lexical variable |
| `LABEL` | `"L_START"`, `"L_LOOP_0"`, ... (`L_` prefix) | Instruction jump target |
| `NULL` | `"NULL"` | DPL `NULL` (`None`) literal |
| `CONST` | `int`, `float`, `bool`, `str`, `None` | Immediate literal constant |
| `IDENT` | Plain string identifier | Function or parameter name |

---

## 3. Complete Instruction Set (35 Opcodes)

### 3.1 Module Metadata

| Opcode | Target | Operands | Semantics |
| --- | --- | --- | --- |
| `HEADER` | None | `[version: CONST]` | Records DPL language version metadata (no-op at runtime). |
| `APP` | None | `[app_name: CONST]` | Records DPL application name metadata (no-op at runtime). |

### 3.2 Control Flow & Program Lifecycle

| Opcode | Target | Operands | Semantics |
| --- | --- | --- | --- |
| `LABEL` | None | `[label: LABEL]` | Declares a unique jump target address (no-op at runtime). |
| `JMP` | None | `[label: LABEL]` | Unconditionally sets `ip = addr(label)`. |
| `JMP_IF_FALSE` | None | `[cond: val, label: LABEL]` | Evaluates truthiness of `cond`; if falsy, sets `ip = addr(label)`. |
| `HALT` | None | `[]` | Terminates program execution normally. |

### 3.3 Functions

| Opcode | Target | Operands | Semantics |
| --- | --- | --- | --- |
| `FUNC_BEGIN` | None | `[name: IDENT, *params: IDENT]` | Marks start of a function body. Top-level functions are indexed before `L_START`; nested functions capture the enclosing frame when declared. |
| `FUNC_END` | None | `[name: IDENT]` | Marks end of a function body matching the enclosing `FUNC_BEGIN`. |
| `CALL` | `TEMP` | `[callee: IDENT, *args: val]` | Calls a built-in (21 total) or user-defined function; stores return value in `target`. |
| `RET` | None | `[value: val \| NULL]` | Pops current call frame and stores `value` into the caller's `return_target`. |

### 3.4 Data & Variables

| Opcode | Target | Operands | Semantics |
| --- | --- | --- | --- |
| `LOAD_CONST` | `TEMP` | `[value: CONST]` | Loads an immediate literal (`NUMBER`, `STRING`, `BOOLEAN`, `NULL`) into `target`. |
| `LOAD` | `TEMP` | `[var: VAR]` | Reads `$var` from the lexical scope chain into `target`. Raises runtime error if undeclared. |
| `DECL_STORE` | `VAR` | `[value: val]` | Declares/overwrites `$var` in the current frame's local scope. |
| `STORE` | `VAR` | `[value: val]` | Assigns `$var` in the nearest enclosing scope where it is declared. Raises runtime error if undeclared. |

### 3.5 Arithmetic

| Opcode | Target | Operands | Semantics |
| --- | --- | --- | --- |
| `ADD` | `TEMP` or `VAR` | `[left: val, right: val]` | Adds two `NUMBER`s, or concatenates as `STRING` if either operand is a `STRING` (enforcing `max_string_len`). Also accepts immediate integer `1` emitted for loop increments. |
| `SUB` | `TEMP` | `[left: val, right: val]` | Subtracts two `NUMBER`s. |
| `MUL` | `TEMP` | `[left: val, right: val]` | Multiplies two `NUMBER`s. |
| `DIV` | `TEMP` | `[left: val, right: val]` | Divides two `NUMBER`s. Promotes whole-number quotients to `int`. Raises runtime error on divisor `0`. |
| `MOD` | `TEMP` | `[left: val, right: val]` | Remainder of two `NUMBER`s. Raises runtime error on divisor `0`. |

### 3.6 Comparison

| Opcode | Target | Operands | Semantics |
| --- | --- | --- | --- |
| `CMP_EQ` | `TEMP` | `[left: val, right: val]` | Strict equality (`int`/`float` numeric equality; otherwise same type and equal value). |
| `CMP_NE` | `TEMP` | `[left: val, right: val]` | Negation of `CMP_EQ`. |
| `CMP_LT` | `TEMP` | `[left: val, right: val]` | Less-than on two `NUMBER`s or two `STRING`s. |
| `CMP_LE` | `TEMP` | `[left: val, right: val]` | Less-than-or-equal on two `NUMBER`s or two `STRING`s. |
| `CMP_GT` | `TEMP` | `[left: val, right: val]` | Greater-than on two `NUMBER`s or two `STRING`s. |
| `CMP_GE` | `TEMP` | `[left: val, right: val]` | Greater-than-or-equal on two `NUMBER`s or two `STRING`s. |

### 3.7 Logical & Unary

| Opcode | Target | Operands | Semantics |
| --- | --- | --- | --- |
| `LOGIC_AND` | `TEMP` | `[left: val, right: val]` | Returns `bool(truthy(left) and truthy(right))`. |
| `LOGIC_OR` | `TEMP` | `[left: val, right: val]` | Returns `bool(truthy(left) or truthy(right))`. |
| `UNOP_-` | `TEMP` | `[operand: val]` | Numeric negation. Raises runtime error if operand is not a `NUMBER`. |
| `UNOP_NOT` | `TEMP` | `[operand: val]` | Logical negation: `not truthy(operand)`. |

### 3.8 Collections

| Opcode | Target | Operands | Semantics |
| --- | --- | --- | --- |
| `LIST_NEW` | `TEMP` | `[*elements: val]` | Allocates a new `LIST` containing the evaluated operands. Charges `max_collection_items`. |
| `MAP_NEW` | `TEMP` | `[k0, v0, k1, v1, ...]` | Allocates a new `MAP` from an even number of key/value operands (keys formatted as strings). Charges `max_collection_items`. |
| `INDEX_GET` | `TEMP` | `[container: val, index: val]` | Indexes a `LIST` (bounds-checked integer), `MAP` (`NULL` if missing), or `STRING` (`""` if out of bounds). |
| `INDEX_SET` | None | `[container: val, index: val, value: val]` | Mutates a `LIST` element (bounds-checked integer) or `MAP` entry. |

### 3.9 Input & Output

| Opcode | Target | Operands | Semantics |
| --- | --- | --- | --- |
| `PRINT` | None | `[*values: val]` | Formats each value with DPL formatting rules, joins with `" "`, and appends to stdout (enforcing line & char limits). |
| `INPUT` | `TEMP` or `VAR` | `[prompt: val \| NULL]` | If `prompt` is not `NULL`, emits it to stdout first. Reads the next line from program `inputs` (truncated to `max_string_len`), or raises a runtime error if exhausted. |

---

## 4. IR Verification Rules (`IRVerifier`)

Before execution, `IRVerifier` rejects malformed programs if any of the following fail:

1. Every opcode must be one of the 35 valid `IROpcode` values.
2. Operand arity must match the opcode specification (`MAP_NEW` must have an even number of args).
3. Target presence and kind must match the opcode specification (`VAR`, `TEMP`, `VAR|TEMP`, or `None`).
4. Every `LABEL` name must be unique.
5. Every `JMP` and `JMP_IF_FALSE` must reference a defined label.
6. Every `FUNC_BEGIN` must have a matching `FUNC_END` with the same name, unique parameter names, and no overlapping/nested unclosed blocks.
7. Program must define an `L_START` entry label and at least one `HALT` instruction.

---

## 5. Lowering Notes & AST Compatibility

* **`CONTINUE` in `REPEAT` / `REPEAT ... FROM ... TO`**: `IRGenerator` emits `JMP L_LOOP_k` / `JMP L_RANGE_k` for `CONTINUE`. Without adjustment, jumping to the header would skip the loop increment instruction. `IRVerifier` identifies `L_LOOP_*` and `L_RANGE_*` back-edge patterns without altering the IR stream (preserving Phase 9 self-hosting IR hash equivalence) and redirects internal body `CONTINUE` jumps to the increment instruction.
* **Loop Bounds Validation**: On initial entry to a `REPEAT` count loop or `REPEAT ... FROM ... TO` range loop, the VM enforces the exact same type, integer, non-negative, and `max_loop_iterations` checks as the reference AST interpreter.
* **`LOGIC_AND` / `LOGIC_OR`**: Current v0.1/v0.2 IR evaluates both operands before emitting `LOGIC_AND`/`LOGIC_OR`. Pure boolean expressions behave identically to the AST interpreter; expressions whose right-hand side relies on short-circuit side effects should be lowered with branches in a future IR revision.
* **Resource Limits**: The VM enforces `max_steps` (default `250,000` IR instructions), `max_loop_iterations` (`10,000`), `max_call_depth` (`64`), `max_output_lines` (`1,000`), `max_output_chars` (`262,144`), `max_string_len` (`16,384`), and `max_collection_items` (`25,000`).
