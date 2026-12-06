# Dolphin Language (DPL) — Web Compiler (`web-es2022`)

The Phase 5 Web Compiler (`dpl/web_backend.py`) implements `dpl.extensions.WebBackend` via `ES2022WebBackend`, translating **verified** DPL Three-Address IR into standalone, runnable ES2022 web application projects.

## Compilation Pipeline

```
DPL Source -> Lexer -> Parser -> SemanticAnalyzer -> IRGenerator -> IRVerifier -> ES2022WebBackend
```

## Generated Project Layout

- `index.html` — Strict CSP (`default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'none';`), `referrer=no-referrer`, zero inline scripts or styles.
- `src/styles.css` — Self-contained dark UI stylesheet with no external resources.
- `src/runtime.js` — `DPLRuntimeError` and `DPLRuntime` enforcing identical bounds and semantics as the Python AST interpreter and IR VM (including banker's rounding and Python-compatible modulo sign).
- `src/program.js` — Translated ES2022 module compiled from verified IR basic blocks.
- `src/program.js.map` — Optional Source Map v3 (Base64 VLQ line mappings + `sourcesContent`).
- `src/main.js` — Browser mount entry (`emit_bundle_entry`) using `textContent` and `createElement` exclusively.
- `package.json` & `vite.config.js` — Vite ES2022 build configuration plus a zero-install static HTTP server script.
- `README.md` — Local run instructions, security notes, and supported feature list.

## Supported Features (Tested Across AST, VM, and Web)

- All 35 verified DPL IR opcodes (variables, arithmetic, comparisons, logic, unary ops, `IF`/`ELSE IF`/`ELSE`, `REPEAT`, `REPEAT ... FROM ... TO` with outer variable save/restore, `WHILE`, `BREAK`, `CONTINUE`, top-level & nested `FUNC`, closures, recursion, `LIST`, `MAP`, indexing, `PRINT`, `INPUT`).
- All 21 v0.1/v0.2 built-in functions.
- Pure client-safe standard library modules: `STRING`, `NUMBER`, `BOOLEAN`, `MATH`.

## Explicitly Unsupported in Standalone Static Bundles

- Server-capability modules: `AI`, `FILE`, `HTTP`.
- Remaining Phase 4 modules not yet ported to `src/runtime.js`: `ARRAY`, `LIST`, `MAP`, `TYPE`, `ERROR`, `JSON`, `DATE`, `TIME`, `RANDOM`, `MODULE`.

Programs importing unsupported modules fail at compile time with an exact diagnostic rather than emitting unsafe stubs.

## Server API & IDE Export

- Endpoint: `POST /api/compile/web` (`{ code, sourceFileName?, mountSelector?, includeSourceMap?, defaultInputs? }`).
- Executes compilation inside the isolated Python subprocess (`python3 -I -B dpl/cli.py --compile-web`) with stripped environment, read-only working directory, resource limits, rate limiting, and concurrency limiting.
- **Never executes generated JavaScript on the host server.**
- IDE: Click **Export Web** in the Editor toolbar to inspect generated files, toggle Source Map v3, copy individual files, or download a `.zip` archive.
