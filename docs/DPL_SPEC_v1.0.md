# Dolphin Programming Language — Specification v1.0 (Frozen)

- **Language Header:** `DOLPHIN 1.0`
- **Release Version:** `1.0.0`
- **Status:** Frozen public specification

## 1. Program Structure

Every executable DPL program begins with a language header and application declaration, followed by optional `IMPORT` directives, optional `FUNC` declarations, and exactly one `START { ... }` block. Imported local library modules (`IMPORT "file.dpl"`) may omit `START`.

```dpl
DOLPHIN 1.0
APP "MyApp"
IMPORT MATH

FUNC area(r) {
  RETURN MATH.PI() * r * r
}

START {
  PRINT area(5)
}
```

The complete formal grammar is frozen in [`DPL_GRAMMAR.ebnf`](./DPL_GRAMMAR.ebnf).

## 2. Lexical Rules & Types

- **Keywords (uppercase):** `DOLPHIN`, `APP`, `IMPORT`, `START`, `LET`, `SET`, `PRINT`, `INPUT`, `IF`, `ELSE`, `REPEAT`, `TIMES`, `FROM`, `TO`, `WHILE`, `BREAK`, `CONTINUE`, `FUNC`, `RETURN`, `TRUE`, `FALSE`, `NULL`, `AND`, `OR`, `NOT`.
- **Strings:** Straight double quotes (`"..."`) and typographic curly quotes (`“...”`). Supported escapes: `\n`, `\t`, `\r`, `\"`, `\\`.
- **Comments:** `//` and `#` to end of line.
- **Runtime Value Types:** `NUMBER` (int/float), `STRING`, `BOOLEAN`, `NULL`, `LIST` (`[...]`), `MAP` (`{key: value}`).

## 3. Compiler & Execution Pipeline

```text
Source (.dpl)
  → Lexer (tokens)
  → Parser (AST)
  → Module Resolver (path-confined local .dpl imports, cycle detection)
  → Semantic Analyzer (multi-scope symbol table, 18-module stdlib & arity checks)
  → IR Generator (35-opcode Three-Address Code IR)
  → Static IRVerifier
  → Target:
      • AST Reference Interpreter (default: mode="ast")
      • Native DPL Virtual Machine (mode="vm")
      • Web Backend (ES2022 HTML/CSS/JS + CSP + Source Map v3)
      • Android Backend (Kotlin 2.0 + Jetpack Compose + Gradle project export)
```

A self-hosting front-end (`dpl/selfhost/`: `ast.dpl`, `lexer.dpl`, `parser.dpl`, `semantic.dpl`, `ir.dpl`, `compiler.dpl`) implements the identical Lexer → Parser → AST → Semantic → IR pipeline in DPL itself and produces byte-for-byte equivalent normalized TAC IR.

## 4. Standard Library & Capability Model

DPL v1.0 ships **18 standard library modules** plus **21 global core built-ins**:

- **Core (no extra permission):** `STRING`, `NUMBER`, `BOOLEAN`, `MATH`, `ARRAY`, `LIST`, `MAP`, `TYPE`, `ERROR`
- **Utility (no extra permission):** `JSON`, `DATE`, `TIME`, `RANDOM`, `MODULE`
- **AI (optional server-side adapter):** `AI` (`GENERATE`, `ANALYZE`, `SUMMARIZE`, `TRANSLATE`, `CLASSIFY`, `CODE`, `EXPLAIN`)
- **Capability-Gated (explicit opt-in permission required):**
  - `FILE` — requires `"file"` permission (sandboxed virtual/scoped paths)
  - `HTTP` — requires `"http"` permission (restricted server-side allowlisted adapter)
  - `DB` — requires `"db"` permission (named aliases only; parameterized single-statement SQL)

Privileged modules (`AI`, `FILE`, `HTTP`, `DB`) are explicitly rejected when compiling standalone client-side Web or Android projects so credentials and privileged host access never leak to untrusted clients.

## 5. Sandbox & Resource Limits

Default untrusted execution enforces hard bounds on source size (64 KB), AST depth (64), execution steps (50,000 AST / 200,000 VM), loop iterations (10,000), call depth (64), output lines (1,000), string length (16,384), POSIX CPU/memory/file-size limits, `shell: false`, stripped subprocess environment, and PEP 578 audit hook enforcement.

## 6. Diagnostics Contract

All compiler and runtime errors return structured diagnostics with `stage` (`lexer`, `parser`, `semantic`, `runtime`, `verifier`), `severity`, `message`, `line`, `column`, and optional `hint` / machine-readable `code`.

## 7. Explicitly Unsupported / Deferred in v1.0

- **Hardware Backend (`IMPORT HW` / `HardwareLibraryInterface`):** Abstract contract only (`dpl/extensions.py`); concrete GPIO/I2C/UART drivers are deferred to Phase 8.
- **Direct APK/AAB Signing:** Android export generates a complete Gradle/Kotlin/Compose project; compiling binaries requires a local Android SDK and Gradle installation.
- **User-Defined Classes / Structs / Generics:** Not part of v1.0; use `MAP` and `FUNC`.
- **Native Binary / LLVM / WebAssembly Backend:** Not part of v1.0.
