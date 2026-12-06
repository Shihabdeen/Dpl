# Migration Guide: DPL v0.1 to v1.0.0

## Compatibility Guarantee

**All valid DPL Core v0.1 programs continue to run without modification in v1.0.0.**

- The language header remains `DOLPHIN 1.0`.
- The default execution mode remains `ast` (the Python reference interpreter).
- All original v0.1 built-ins (`LEN`, `TO_NUM`, `TO_STR`, `TYPE`, `ABS`, `ROUND`) remain available globally without `IMPORT`.
- Existing API fields (`engine: "python-dpl-0.1.0"` for `ast`, `engine: "python-dpl-vm-0.2.0"` for `vm`) are preserved for backward compatibility.

## What Changed & Optional Upgrades

### 1. Native IR Virtual Machine (Opt-In)
Pass `"mode": "vm"` to `POST /api/execute` or select **VM** in the IDE toolbar to execute verified three-address IR on `DPLVirtualMachine`.

### 2. Modular Standard Library (`IMPORT <MODULE>`)
DPL v1.0 adds 18 namespaced modules while preserving global v0.1 built-ins:

```dpl
// v0.1 (still works)
LET r = ROUND(3.14159, 2)

// v1.0 (optional modular style)
IMPORT MATH
LET r = MATH.ROUND(3.14159, 2)
```

Calling a module function (e.g., `MATH.SQRT(9)`) without declaring `IMPORT MATH` is a semantic error.

### 3. Collections & Additional Loop Controls
- List literals (`[1, 2, 3]`), map literals (`{"key": "value"}`), and indexing (`arr[0] = 9`).
- `WHILE <cond> { ... }`, `BREAK`, and `CONTINUE`.

### 4. Privileged Capabilities Require Explicit Permissions
In v1.0, `FILE`, `HTTP`, and `DB` operations fail with `PERMISSION_DENIED` unless the caller explicitly grants `"file"`, `"http"`, or `"db"` in the `permissions` array of `POST /api/execute` (or CLI `--allow`).

### 5. Local `.dpl` Module Imports
Quoted imports (`IMPORT "helper.dpl"`) are strictly confined to the project directory. Relative traversal (`../`) and cyclic imports are rejected.

### 6. Server-Side AI (`IMPORT AI`)
No API key is required for Core DPL. To enable `IMPORT AI` or document analysis, set `GEMINI_API_KEY` in the server environment (`.env` or AI Studio Secrets panel). Never embed keys inside `.dpl` source files.

### 7. Exporting to Web & Android
- Use `Export Web` (`POST /api/compile/web`) for ES2022 browser apps.
- Use `Android` (`POST /api/compile/android`) for Kotlin / Jetpack Compose Android Studio projects.
- Programs importing server-only modules (`AI`, `FILE`, `HTTP`, `DB`) are intentionally rejected by standalone client exports.
