# Dolphin Programming Language — Release Notes v1.0.0

**Release Date:** 2026-12-06  
**Language Spec:** `DOLPHIN 1.0` (Frozen)  
**Backward Compatibility:** Full compatibility with DPL Core v0.1 programs.

## Highlights

- **Frozen Core Language & EBNF Grammar:** Complete specification (`docs/DPL_SPEC_v1.0.md`) and formal EBNF grammar (`docs/DPL_GRAMMAR.ebnf`) covering v0.1 core syntax, lists, maps, `WHILE` / `BREAK` / `CONTINUE`, local `.dpl` module imports, bare standard-library imports, and dotted module calls.
- **Security Foundation:** Isolated Python subprocess execution (`python3 -I -B`, `shell: false`, stripped env), POSIX resource limits, PEP 578 audit hook, sliding-window rate limiting, concurrency caps, body size limits, magic-byte document upload verification, Gemini API quota protection, and secret-redacted logging.
- **Native DPL Virtual Machine (`vm`):** 35-opcode Three-Address Code (TAC) register VM with a static `IRVerifier`, full parity with the default `ast` reference interpreter, and opt-in `mode: "vm"` selector.
- **AI Standard Library (`IMPORT AI`):** Seven operations (`GENERATE`, `ANALYZE`, `SUMMARIZE`, `TRANSLATE`, `CLASSIFY`, `CODE`, `EXPLAIN`) backed by a server-side provider adapter architecture (`GEMINI_API_KEY` kept strictly server-side). Core DPL runs without an AI key.
- **18-Module Standard Library:** `STRING`, `NUMBER`, `BOOLEAN`, `MATH`, `ARRAY`, `LIST`, `MAP`, `TYPE`, `ERROR`, `FILE`, `JSON`, `DATE`, `TIME`, `RANDOM`, `MODULE`, `HTTP`, `AI`, and `DB`, while preserving all v0.1 global built-ins.
- **Web Compiler (`web-es2022`):** Lowers verified DPL IR into standalone HTML, CSS, and ES2022 JavaScript projects with runtime compatibility layer, strict CSP, and Source Map v3 export from the IDE.
- **Android Application Engine (`android-kotlin`):** Exports complete Android Studio projects using Kotlin 2.0, Jetpack Compose (Material 3), Navigation, Gradle Kotlin DSL, explicit permission management (camera, GPS, Bluetooth), and Firebase template configuration.
- **Database Engine (`IMPORT DB`):** Permission-gated parameterized SQL engine with an embedded SQLite adapter (transactions, schema inspection, connection timeouts, row/query limits, multi-statement/injection guards) plus optional PostgreSQL and MySQL adapters.
- **Self-Hosting Compiler (Stage 3):** Six `.dpl` compiler modules (`ast.dpl`, `lexer.dpl`, `parser.dpl`, `semantic.dpl`, `ir.dpl`, `compiler.dpl`) supporting the full v1.0 grammar including all 18 stdlib modules. Compiles itself deterministically (Stage 0 = Stage 1 = Stage 2 SHA-256 fixpoint) and runs on both the AST interpreter and the native IR VM. The Python reference compiler remains preserved alongside it.
- **Reproducible Release Packaging:** Deterministic `.tar.gz` source bundle and `SHA256SUMS.txt` generator (`npm run release:build`).

## Known Limitations & Unsupported Features

- **Hardware Backend (`IMPORT HW`):** Not yet implemented in v1.0.0 (`HardwareLibraryInterface` remains an abstract contract in `dpl/extensions.py`, deferred to Phase 8).
- **Android APK/AAB Binary Builds:** The Android engine generates buildable Gradle/Kotlin projects (`apkGenerated: false` in export metadata). Compiling `.apk`/`.aab` files requires an external Android SDK environment.
- **PostgreSQL & MySQL Drivers:** Optional Python DB drivers (`psycopg`/`psycopg2`, `mysql-connector-python`/`pymysql`) are not bundled; SQLite works out of the box via Python's standard library.
- **Default Execution Mode:** Remains `ast` for stability; switch to `vm` explicitly when testing native IR execution.
