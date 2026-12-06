# Dolphin Language (DPL) Standard Library Reference

Version: `0.4.0` (Phase 4 — Native Runtime & Standard Library)  
Minimum DPL Header: `DOLPHIN 1.0`  
Implementation: `dpl/stdlib.py` (shared identically by both AST interpreter and native IR VM)

---

## 1. Module Import Syntax & Rules

Import standard library modules at the top level before `START { ... }`:

```dpl
DOLPHIN 1.0
APP "StdlibDemo"

IMPORT STRING
IMPORT MATH
IMPORT LIST
IMPORT JSON

START {
  LET nums = LIST.RANGE(1, 6)
  PRINT "Sum:", LIST.SUM(nums)
  PRINT "Pi:", MATH.ROUND(MATH.PI(), 4)
  PRINT STRING.UPPER("dolphin")
}
```

* Calling `<MODULE>.<FUNC>(...)` without `IMPORT <MODULE>` is a compile-time semantic error.
* Unknown module names, unknown functions, and arity mismatches are rejected at compile time with line numbers.
* Local multi-file imports (`IMPORT "helper.dpl"`) coexist seamlessly with standard library imports (`IMPORT MATH`).
* Every module declares its `version`, `minDplVersion`, `dependencies`, and optional `required_permission`.
* All 21 DPL v0.1/v0.2 global built-in functions (`LEN`, `TO_NUM`, `TO_STR`, `TYPE`, `ABS`, `ROUND`, `PUSH`, `POP`, `KEYS`, `HAS`, `CHAR_AT`, `SUBSTR`, `STR_FIND`, `JOIN`, `SPLIT`, `IS_ALPHA`, `IS_DIGIT`, `IS_ALNUM`, `ORD`, `CHR`, `JSON_STR`) remain 100% preserved.

---

## 2. Explicit Permissions for Privileged Modules

| Module | Permission | Security Boundary |
| --- | --- | --- |
| `FILE` | `"file"` | Sandboxed, path-confined in-memory virtual workspace (`32` files, `16 KB`/file, `64 KB` total). Never reads or writes the host OS filesystem. Blocks `..`, leading `/`, `\`, and null bytes. |
| `HTTP` | `"http"` | Restricted server-side adapter. Enforces `https://` only and blocks loopback, private, link-local, metadata, and `.local`/`.internal` hostnames. Never opens sockets inside the Python sandbox. |
| `AI` | `"ai"` | Host-mediated server capability bridge backed by `GEMINI_API_KEY` (Phase 3). Zero credentials inside the sandbox. |

By default, executions grant **no** privileged permissions (`permissions: []`).

---

## 3. Core Libraries (9 Modules)

### `STRING`
`UPPER(s)`, `LOWER(s)`, `TRIM(s)`, `CONTAINS(s, sub)`, `STARTS_WITH(s, prefix)`, `ENDS_WITH(s, suffix)`, `REPLACE(s, old, new)`, `SPLIT(s, sep)`, `JOIN(list, sep)`, `SUBSTR(s, start, end)`, `LEN(s)`, `REPEAT(s, count)`, `REVERSE(s)`, `INDEX_OF(s, sub)`

### `NUMBER`
`PARSE(val)`, `IS_INT(val)`, `IS_FLOAT(val)`, `IS_EVEN(n)`, `IS_ODD(n)`, `IS_FINITE(n)`, `CLAMP(n, min, max)`, `TO_INT(n)`, `TO_FLOAT(n)`, `TO_FIXED(n, digits)`

### `BOOLEAN`
`PARSE(val)`, `TO_BOOL(val)`, `AND(a, b)`, `OR(a, b)`, `NOT(a)`, `XOR(a, b)`, `TO_INT(b)`

### `MATH` *(depends on `NUMBER`)*
`PI()`, `E()`, `ABS(n)`, `MIN(a, b)`, `MAX(a, b)`, `FLOOR(n)`, `CEIL(n)`, `ROUND(n, [digits])`, `SQRT(n)`, `POW(base, exp)`, `SIN(x)`, `COS(x)`, `TAN(x)`, `LOG(x)`, `SIGN(n)`, `GCD(a, b)`

### `ARRAY`
`NEW(size, [fill])`, `LEN(arr)`, `GET(arr, idx)`, `SET(arr, idx, val)`, `SLICE(arr, start, end)`, `CONCAT(a, b)`, `CONTAINS(arr, val)`, `INDEX_OF(arr, val)`, `FILL(arr, val)`

### `LIST` *(depends on `ARRAY`)*
`LEN(xs)`, `PUSH(xs, val)`, `POP(xs)`, `FIRST(xs)`, `LAST(xs)`, `REVERSE(xs)`, `SORT(xs)`, `SLICE(xs, start, end)`, `CONTAINS(xs, val)`, `INDEX_OF(xs, val)`, `REMOVE_AT(xs, idx)`, `RANGE(start, end, [step])`, `SUM(xs)`, `UNIQUE(xs)`, `FLATTEN(xs)`

### `MAP` *(depends on `LIST`)*
`LEN(m)`, `KEYS(m)`, `VALUES(m)`, `ENTRIES(m)`, `HAS(m, key)`, `GET(m, key, [default])`, `SET(m, key, val)`, `DELETE(m, key)`, `MERGE(a, b)`, `CLEAR(m)`

### `TYPE`
`OF(val)`, `IS_NUMBER(val)`, `IS_STRING(val)`, `IS_BOOLEAN(val)`, `IS_NULL(val)`, `IS_LIST(val)`, `IS_MAP(val)`, `IS_ERROR(val)`, `CHECK(val, expectedType)`

### `ERROR` *(depends on `TYPE`)*
`NEW(code, message)`, `IS_ERROR(val)`, `CODE(err)`, `MESSAGE(err)`, `THROW(code, message)`, `ASSERT(cond, message)`

---

## 4. Advanced Libraries (8 Modules)

### `FILE` *(permission: `"file"`, depends on `ERROR`)*
`READ(path)`, `WRITE(path, content)`, `APPEND(path, content)`, `EXISTS(path)`, `DELETE(path)`, `LIST([prefix])`, `SIZE(path)`

### `JSON` *(depends on `STRING`, `MAP`, `LIST`)*
`PARSE(text)`, `STRINGIFY(val, [pretty])`, `IS_VALID(text)`

### `DATE` *(depends on `NUMBER`, `STRING`)*
`TODAY()`, `FROM_PARTS(year, month, day)`, `YEAR(iso)`, `MONTH(iso)`, `DAY(iso)`, `WEEKDAY(iso)`, `ADD_DAYS(iso, days)`, `DIFF_DAYS(isoA, isoB)`, `IS_LEAP(year)`

### `TIME` *(depends on `NUMBER`, `DATE`)*
`NOW_ISO()`, `NOW_MS()`, `FORMAT_MS(ms)`, `FROM_SECONDS(sec)`, `DIFF_MS(a, b)`, `PARSE_ISO(iso)`

### `RANDOM` *(depends on `NUMBER`, `LIST`)*
`SEED(n)`, `FLOAT()`, `INT(min, max)`, `BOOL()`, `CHOICE(list)`, `SHUFFLE(list)`

### `MODULE` *(depends on `LIST`, `MAP`)*
`LIST()`, `IMPORTED()`, `INFO(name)`, `HAS(name)`, `VERSION()`, `DEPS(name)`, `PERMISSIONS()`

### `HTTP` *(permission: `"http"`, depends on `ERROR`, `STRING`, `MAP`)*
`GET(url)`, `POST(url, body)`, `IS_ALLOWED_URL(url)`, `ENCODE_QUERY(map)`

### `AI` *(permission: `"ai"`, depends on `STRING`, `ERROR`)*
`GENERATE(prompt)`, `ANALYZE(text)`, `SUMMARIZE(text)`, `TRANSLATE(text, language)`, `CLASSIFY(text)`, `CODE(prompt)`, `EXPLAIN(code)`
