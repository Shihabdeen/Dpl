# Dolphin Programming Language (DPL) — v1.0.0

Dolphin Programming Language (DPL) is a complete, sandboxed programming language ecosystem featuring a 5-stage Python reference compiler, a native 35-opcode Three-Address IR Virtual Machine, a self-hosting compiler written in DPL itself, an 18-module capability-gated standard library (including AI and parameterized SQL database engines), concrete Web (ES2022) and Android (Kotlin / Jetpack Compose) project compilers, an isolated Express backend, and a browser-based IDE.

## Status & Target Support Matrix (v1.0.0)

| Component / Target | Status | Notes |
|---|---|---|
| Core Language (`DOLPHIN 1.0`) | **Supported (Frozen)** | Full backward compatibility with v0.1 programs |
| AST Reference Interpreter (`ast`) | **Supported (Default)** | Sandboxed tree-walking interpreter |
| Native IR Virtual Machine (`vm`) | **Supported (Opt-in)** | Register-based VM with static `IRVerifier` |
| Self-Hosting Compiler (`dpl/selfhost/`) | **Supported (Stage 3)** | 6 `.dpl` modules; matches Python reference IR byte-for-byte |
| Standard Library (18 modules) | **Supported** | 9 core + 7 advanced + `AI` + `DB`; privileged ops capability-gated |
| AI Engine (`IMPORT AI`) | **Supported (Optional)** | Server-side adapter (`GEMINI_API_KEY`); Core works without any key |
| Database Engine (`IMPORT DB`) | **Supported (SQLite)** | Parameterized SQLite built-in; optional PostgreSQL & MySQL adapters |
| Web Compiler (`web-es2022`) | **Supported** | Exports standalone HTML/CSS/ES2022 JS + CSP + Source Map v3 |
| Android Engine (`android-kotlin`) | **Project Export Only** | Exports Gradle/Kotlin/Jetpack Compose project; APK/AAB requires local Android SDK |
| Hardware Backend (`IMPORT HW`) | **Not Implemented** | Abstract interface only (`dpl/extensions.py`); deferred to Phase 8 |

## Architecture

```text
├── dpl/                        # Python 3.11+ compiler, VM, stdlib, and backends
│   ├── tokens.py               # Token types & keyword registry
│   ├── lexer.py                # Scanner (straight " and curly “ ” quotes)
│   ├── ast_nodes.py            # AST dataclasses with JSON serialization
│   ├── parser.py               # Recursive-descent parser
│   ├── semantic.py             # Multi-scope symbol table, stdlib & arity validator
│   ├── ir.py                   # Three-address code (TAC) IR generator
│   ├── vm.py                   # Static IRVerifier + 35-opcode DPLVirtualMachine
│   ├── interpreter.py          # Reference tree-walking AST interpreter
│   ├── stdlib.py               # 18-module capability-gated standard library
│   ├── ai_stdlib.py            # AI standard library bridge (`IMPORT AI`)
│   ├── db_stdlib.py            # Parameterized SQLite + Postgres/MySQL adapters (`IMPORT DB`)
│   ├── web_backend.py          # ES2022 JavaScript Web project generator
│   ├── android_backend.py      # Kotlin + Jetpack Compose Android Studio generator
│   ├── bootstrap.py            # Differential equivalence & Stage 0/1/2 fixpoint verifier
│   ├── sandbox.py              # PEP 578 audit hook & POSIX resource limits
│   ├── cli.py                  # Isolated JSON stdin/stdout CLI entry point
│   ├── selfhost/               # Self-hosting DPL compiler written in DPL (6 modules)
│   └── tests/                  # Automated Python unittest suite
├── server.ts & server/         # Isolated Express backend, security guards, AI & doc analysis
├── src/                        # React + TypeScript + Tailwind CSS browser IDE
├── docs/                       # Frozen v1.0 spec, EBNF grammar, migration & release notes
├── examples/                   # Sample DPL applications
└── scripts/build_release.py    # Deterministic release archive & SHA-256 generator
```

## Quickstart & Installation

### Prerequisites
- **Node.js** 20+ (or **Bun** 1.1+)
- **Python** 3.10+ on `PATH` (standard library only; no external Python packages required for Core or SQLite)
- Optional: `GEMINI_API_KEY` for `IMPORT AI` and server-side document analysis (configured via `.env` / Secrets panel; never needed for Core DPL)

### Install & Run
```bash
# 1. Install dependencies
npm install

# 2. (Optional) Configure environment variables from template
cp .env.example .env

# 3. Start the IDE and API server on http://localhost:3000
npm run dev
```

### Verification & Release Commands
```bash
# Run all automated Python compiler, VM, stdlib, DB, backend, bootstrap, and release tests
npm run test:dpl

# Run server security and AI adapter integration tests (requires running server on port 3000)
npm run test:security
npm run test:ai

# Run every suite together
npm run test:all

# Type-check and build the web IDE
npm run lint
npm run build

# Build a reproducible v1.0.0 release archive and SHA-256 checksums in release/
npm run release:build
```

## Hello World (`DOLPHIN 1.0`)

```dpl
DOLPHIN 1.0
APP "HelloDolphin"

START {
  LET name = "Dolphin"
  LET version = "1.0.0"
  PRINT "Hello from", name, version
}
```

## Documentation

- [Language Specification v1.0](docs/DPL_SPEC_v1.0.md)
- [Formal Grammar (EBNF)](docs/DPL_GRAMMAR.ebnf)
- [IR Instruction Set Reference](docs/DPL_IR_SPEC.md)
- [Standard Library Reference (18 Modules)](docs/DPL_STDLIB.md)
- [Database Engine Guide (`IMPORT DB`)](docs/DPL_DATABASE_ENGINE.md)
- [Web Compiler Guide (`web-es2022`)](docs/DPL_WEB_COMPILER.md)
- [Android Engine Guide (`android-kotlin`)](docs/DPL_ANDROID_ENGINE.md)
- [Migration Guide: v0.1 to v1.0](docs/DPL_MIGRATION_v0.1_to_v1.0.md)
- [Release Notes: v1.0.0](docs/DPL_RELEASE_NOTES_v1.0.md)
