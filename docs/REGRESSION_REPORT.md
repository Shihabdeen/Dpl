# Dolphin Programming Language (DPL) — Regression Test & Release Gate Report

- **Date:** 2026-12-06
- **Release Target:** DPL `v1.0.0` (`DOLPHIN 1.0`, frozen spec)
- **Overall Gate Decision:** **APPROVED WITH DOCUMENTED EXCEPTIONS** (0 test failures, 0 regressions, 0 security vulnerabilities; 1 environment-dependent Android SDK test skipped; Hardware backend deferred to Phase 8 as documented)

---

## 1. Executive Summary

| Category | Executed | Passed | Failed / Errors | Skipped | Status |
|---|---:|---:|---:|---:|---|
| Python Compiler, VM, Stdlib, DB, Backends, Bootstrap & Release (`unittest`) | 169 | 168 | 0 | 1 | **PASS** |
| Server Security Integration Tests (`npm run test:security`) | 13 | 13 | 0 | 0 | **PASS** |
| Server AI Adapter & Security Tests (`npm run test:ai`) | 13 | 13 | 0 | 0 | **PASS** |
| **Total Automated Tests** | **195** | **194** | **0** | **1** | **PASS** |
| TypeScript Type Check (`tsc --noEmit`) | 1 | 1 | 0 | 0 | **PASS** |
| Production Build (`vite build`) | 1 | 1 | 0 | 0 | **PASS** |
| Dependency Security Audit (`bun audit` — 266 packages) | 1 | 1 | 0 | 0 | **PASS** |
| Live Dev Server & API Endpoint Checks | 11 | 11 | 0 | 0 | **PASS** |
| Example Application Verification (`/examples/*.dpl`) | 5 | 5 | 0 | 0 | **PASS** |
| Core File Inventory Integrity Check | 44 | 44 | 0 | 0 | **PASS** |

---

## 2. Detailed Test Matrix

### 2.1 Python Unit & Integration Suites (`dpl/tests/test_*.py` — 46.38s total)

| Test Name / Module | Expected Result | Actual Result | Pass / Fail | Error / Skip Details |
|---|---|---|---|---|
| `test_dpl` (Core v0.1 lexer, parser, semantic, IR, interpreter) | 23/23 pass | 23 passed, 0 failed | **PASS** | None |
| `test_v02_features` (Lists, maps, `WHILE`/`BREAK`/`CONTINUE`, module imports, path traversal & cycle blocks) | 8/8 pass | 8 passed, 0 failed | **PASS** | None |
| `test_security` (Sandbox isolation, audit hook, shell/file/socket blocks, recursion/loop/output limits) | 15/15 pass | 15 passed, 0 failed | **PASS** | None |
| `test_vm` (Native 35-opcode TAC IR VM, `IRVerifier`, AST default mode, all IDE examples AST=VM parity) | 39/39 pass | 39 passed, 0 failed | **PASS** | None |
| `test_ai` (AI stdlib, mock provider, missing key, error handling, secret leakage, 7 AI operations) | 15/15 pass | 15 passed, 0 failed | **PASS** | None |
| `test_stdlib` (18-module registry, core & advanced modules, dependency/version checks, capability gates) | 18/18 pass | 18 passed, 0 failed | **PASS** | None |
| `test_web_backend` (ES2022 Web compiler, AST/VM/Web 3-way parity, CSP, escaping, Source Map v3) | 15/15 pass | 15 passed, 0 failed | **PASS** | None |
| `test_android_backend` (Kotlin/Compose codegen, manifest, package ID, permissions, Gradle project) | 10 pass, 1 skip if no SDK | 10 passed, 1 skipped | **PASS** | `test_11_gradle_assemble_debug_when_sdk_available` skipped: Android SDK + Gradle not installed in this environment |
| `test_db` (SQLite CRUD, transactions, rollback, schema, timeouts, SQL injection defense, optional Postgres/MySQL) | 14/14 pass | 14 passed, 0 failed | **PASS** | None |
| `test_bootstrap` (14-program corpus A=B, 6 self-host modules Stage 0=1=2 fixpoint, `IRVerifier`, Compiler B on native VM) | 5/5 pass | 5 passed, 0 failed | **PASS** | None |
| `test_release` (v1.0.0 metadata, frozen docs, example apps AST=VM, Web/Android emit, deterministic `.tar.gz` SHA-256) | 6/6 pass | 6 passed, 0 failed | **PASS** | None |

### 2.2 Node.js / Express Security & AI Integration Suites

| Test Name | Expected Result | Actual Result | Pass / Fail | Error Details |
|---|---|---|---|---|
| `npm run test:security` (`server/test_security.ts`) | 13/13 pass (rate/concurrency/quota limiters, magic-byte upload checks, key redaction, live HTTP 413/400/503) | 13 passed, 0 failed | **PASS** | None |
| `npm run test:ai` (`server/test_ai.ts`) | 13/13 pass (7 mock AI ops, missing key 503, disabled 503, invalid input 400, timeout 504, failure 502, rate/quota, response cap, secret redaction, live HTTP) | 13 passed, 0 failed | **PASS** | None |
| `bun audit` | 0 known vulnerabilities | 0 vulnerabilities found across 266 packages (218ms) | **PASS** | None |

### 2.3 Type Checking & Production Build

| Test Name | Expected Result | Actual Result | Pass / Fail | Error Details |
|---|---|---|---|---|
| TypeScript Type Check (`tsc --noEmit`) | Exit code 0, zero diagnostics | Linting completed successfully (`$ tsc --noEmit`) | **PASS** | None |
| Production Build (`vite build` / `compile_applet`) | Exit code 0, clean bundle | Build succeeded — applet compiled cleanly | **PASS** | None |

### 2.4 Live Development Server, Browser IDE & API Checks (`http://127.0.0.1:3000`)

| Test Name | Expected Result | Actual Result | Pass / Fail | Error Details |
|---|---|---|---|---|
| `GET /` (Browser IDE HTML entry) | HTTP 200 with `<title>` and `<div id="root">` | HTTP 200, 1,455 bytes, `hasRoot: true`, `hasTitle: true` | **PASS** | Note: headless DOM click-through not executed (no headless browser tool in runtime) |
| `GET /api/health` | HTTP 200, `ok: true` | HTTP 200, `ok: true` | **PASS** | None |
| `GET /api/ai/status` | HTTP 200, 7 operations, no key leaked | HTTP 200, `ops: 7`, `noKeyLeak: true` | **PASS** | None |
| `POST /api/execute` (default AST mode) | HTTP 200, `ok: true`, `engine: python-dpl-0.1.0`, `output: ["120"]` | HTTP 200, `ok: true`, `engine: python-dpl-0.1.0`, `output: ["120"]` | **PASS** | None |
| `POST /api/execute` (`mode: "vm"`) | HTTP 200, `ok: true`, `engine: python-dpl-vm-0.2.0`, `output: ["120"]` | HTTP 200, `ok: true`, `engine: python-dpl-vm-0.2.0`, `output: ["120"]` | **PASS** | None |
| `POST /api/execute` (`IMPORT DB`, no permission) | HTTP 200, `ok: false`, `PERMISSION_DENIED` | HTTP 200, `ok: false`, `denied: true` (`PERMISSION_DENIED`) | **PASS** | None |
| `POST /api/execute` (`IMPORT DB`, `permissions: ["db"]`) | HTTP 200, `ok: true`, `output: ["Ada"]` | HTTP 200, `ok: true`, `output: ["Ada"]` | **PASS** | None |
| `POST /api/compile/web` | HTTP 200, `ok: true`, generated project files | HTTP 200, `ok: true`, `fileCount: 9` | **PASS** | None |
| `POST /api/compile/android` | HTTP 200, `ok: true`, Gradle/Kotlin project, `apkGenerated: false` | HTTP 200, `ok: true`, `fileCount: 20`, `apkGenerated: false` | **PASS** | None |
| `GET /api/bootstrap/modules` | HTTP 200, `ok: true`, 6 self-host modules | HTTP 200, `ok: true`, `moduleCount: 6` | **PASS** | None |
| `POST /api/bootstrap/compare` (`IMPORT DB` program) | HTTP 200, `ok: true`, `equivalent: true` | HTTP 200, `ok: true`, `equivalent: true`, `hash: 506bd0309640cb39` | **PASS** | None |

### 2.5 Example Applications (`/examples/*.dpl`)

| Example File | Expected Result | Actual Result | Pass / Fail | Notes |
|---|---|---|---|---|
| `01_hello_dolphin.dpl` | AST & VM output `["Hello from Dolphin 1.0.0"]` | AST=VM: `["Hello from Dolphin 1.0.0"]` | **PASS** | Verifies v0.1 backward compatibility |
| `02_student_gradebook_stdlib.dpl` | AST & VM match JSON summary | AST=VM: `['{"course":"CS101","count":5,"average":87,"highest":96,"grade":"B"}']` | **PASS** | Exercises `MATH`, `STRING`, `LIST`, `JSON` |
| `03_student_database.dpl` (with `["db"]`) | AST & VM output `["2", "Ada 98", "Grace 95"]` | AST=VM: `["2", "Ada 98", "Grace 95"]` | **PASS** | Exercises SQLite parameterized CRUD + transactions |
| `04_ai_assistant.dpl` (no AI key) | Compiles through IR; clean runtime error at line 8 | Parsed, analyzed, verified; runtime error `AI capability is not enabled or configured for this execution.` at line 8 | **PASS** | Expected behavior without server `GEMINI_API_KEY` |
| `05_fibonacci_web_android.dpl` | AST & VM match `0..13`; emits Web & Android | AST=VM: `["0","1","1","2","3","5","8","13"]`; Web & Android emit verified in `test_release` | **PASS** | Multi-target portable program |

Built-in IDE example programs in `src/data/examples.ts` are also verified for AST/VM equivalence by `test_vm.test_04_all_ide_examples_equivalent_ast_and_vm` (**PASS**).

### 2.6 File Integrity & Checkpoint Comparison

| Check | Expected Result | Actual Result | Pass / Fail | Notes |
|---|---|---|---|---|
| Accidental file deletion check | 0 missing core files | 44 / 44 core files present (`MISSING_EXPECTED_FILES: []`) | **PASS** | No accidental deletions |
| Accidental feature removal check | All Phases 1–7, 9 & Core v0.1 intact | Python reference compiler, AST default mode, VM opt-in mode, 18 stdlib modules, Web & Android exports, doc analysis, and 6-module self-hosting compiler all present and passing | **PASS** | Progressive Python test growth: `144` (Phase 6) → `158` (Phase 7) → `163` (Phase 9 parity) → `169` (Phase 10) |
| Git repository diff | Diff against previous commit if `.git` exists | Workspace has no `.git` directory (`fatal: not a git repository`) | **INFO** | Verified via core file inventory and deterministic release manifest (`release/dpl-v1.0.0-manifest.json`, 58 files) |
| Reproducible release artifacts | `dpl-v1.0.0.tar.gz`, manifest, and `SHA256SUMS.txt` present | All 3 files present in `release/`; deterministic SHA-256 verified by `test_release.test_06_reproducible_release_build_is_deterministic` | **PASS** | `sha256sum -c` passed on build |

---

## 3. Files Changed in Latest Release Cycle (Phases 7, 9 Parity & 10)

### Added
- `dpl/db_stdlib.py` — Parameterized SQLite engine + optional PostgreSQL/MySQL adapters (`IMPORT DB`)
- `dpl/tests/test_db.py` — 14 database & SQL-injection defense tests
- `dpl/tests/test_release.py` — 6 v1.0.0 release & deterministic build tests
- `docs/DPL_DATABASE_ENGINE.md` — Database engine reference
- `docs/DPL_SPEC_v1.0.md` — Frozen Language Specification v1.0
- `docs/DPL_RELEASE_NOTES_v1.0.md` — Official v1.0.0 release notes
- `docs/DPL_MIGRATION_v0.1_to_v1.0.md` — v0.1 to v1.0.0 migration guide
- `docs/REGRESSION_REPORT.md` — This regression test & release gate report
- `examples/01_hello_dolphin.dpl` — Classic v0.1 greeting example
- `examples/02_student_gradebook_stdlib.dpl` — Standard library showcase
- `examples/03_student_database.dpl` — Parameterized SQLite example
- `examples/04_ai_assistant.dpl` — AI standard library example
- `examples/05_fibonacci_web_android.dpl` — Multi-target portable example
- `scripts/build_release.py` — Deterministic `.tar.gz` + manifest + `SHA256SUMS.txt` generator

### Modified
- `dpl/__init__.py` — Bumped `__version__` to `"1.0.0"`, added `__spec_status__ = "frozen"`
- `dpl/extensions.py` — Updated status docstring for v1.0.0 (5 implemented, Hardware deferred)
- `dpl/stdlib.py` — Registered `"DB"` module (18 modules total) and `"db"` permission gate
- `dpl/cli.py` — Added `db_manager` injection and ephemeral `:memory:` SQLite lifecycle for `"db"` permission
- `dpl/web_backend.py` — Added `"DB"` to `PRIVILEGED_SERVER_ONLY_MODULES` (also enforced by `android_backend.py`)
- `dpl/selfhost/lexer.dpl` — Added `DOT` token
- `dpl/selfhost/parser.dpl` — Added bare stdlib `IMPORT IDENT` and dotted `MODULE.FUNC(...)` call parsing
- `dpl/selfhost/semantic.dpl` — Added validation & arity checks for all 18 standard library modules
- `dpl/bootstrap.py` — Added 6 stdlib/AI/DB corpus programs (14 total), `verify_normalized_ir()`, and `engine="vm"` support
- `dpl/tests/test_stdlib.py` — Updated expected module count from 17 to 18
- `dpl/tests/test_bootstrap.py` — Added `IRVerifier` and native VM execution bootstrap tests (5 total)
- `docs/DPL_GRAMMAR.ebnf` — Added bare stdlib `IMPORT`, dotted `module_call`, and `DOT` token
- `server.ts` — Added `"db"` to `ALLOWED_PERMS` on `POST /api/execute`
- `src/data/examples.ts` — Synced `FUTURE_INTERFACES` statuses with verified v1.0.0 implementation state
- `package.json` — Set `"version": "1.0.0"`, added `test:all` and `release:build` scripts
- `README.md` — Replaced v0.1 README with v1.0.0 documentation, install guide, and support matrix

---

## 4. Remaining Issues & Known Limitations

1. **Hardware Backend (`IMPORT HW`) Not Implemented (Non-Regression / Deferred):** `HardwareLibraryInterface` in `dpl/extensions.py` remains an abstract contract deferred to Phase 8. Explicitly labelled as unsupported in `README.md`, `docs/DPL_SPEC_v1.0.md`, `docs/DPL_RELEASE_NOTES_v1.0.md`, and `src/data/examples.ts`.
2. **Android Binary Compilation Untested Locally (Environment Limitation):** `test_11_gradle_assemble_debug_when_sdk_available` is skipped because Android SDK and Gradle are not installed in this container. Project export (`apkGenerated: false`) passes all 10 automated validation tests.
3. **No `.git` Metadata in Workspace:** Checkpoint comparison used the verified test-count baseline and a 44-file inventory check instead of `git diff`.
4. **Browser IDE UI Click-Through:** Entry HTML (`GET /`), TypeScript compilation, Vite production bundle, and all 10 JSON API endpoints were verified live; interactive headless browser automation was not executed in this environment.
5. **Release Bundle Refresh:** After adding `docs/REGRESSION_REPORT.md`, re-run `npm run release:build` if shipping a new archive so this report is included in `dpl-v1.0.0.tar.gz` and `SHA256SUMS.txt`.
