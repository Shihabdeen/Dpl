# Dolphin Language (DPL) — Database Engine (`IMPORT DB`)

Phase 7 implements `dpl.extensions.DatabaseLibraryInterface` (`dpl/db_stdlib.py`) as the modular `IMPORT DB` standard library across both the AST interpreter and the native IR VM.

## Syntax Example

```dpl
DOLPHIN 1.0

APP "StudentDirectory"

IMPORT DB

START {
  DB.EXECUTE("CREATE TABLE students (id INTEGER PRIMARY KEY, name TEXT NOT NULL)", [])
  DB.EXECUTE("INSERT INTO students (id, name) VALUES (?, ?)", [1, "Ada Lovelace"])

  LET result = DB.QUERY(
    "SELECT name FROM students WHERE id = ?",
    [1]
  )
  PRINT result
}
```

## API Reference (`IMPORT DB`)

Requires explicit `"db"` runtime permission (denied by default).

| Function | Args | Returns | Description |
| :--- | :--- | :--- | :--- |
| `DB.QUERY(sql, [params])` | 1–2 | `LIST` of `MAP` | Parameterized read-only `SELECT`/`WITH`/`EXPLAIN` query. |
| `DB.QUERY_ONE(sql, [params])` | 1–2 | `MAP` or `NULL` | Returns first matching row or `NULL`. |
| `DB.EXECUTE(sql, [params])` | 1–2 | `NUMBER` | Parameterized `INSERT`, `UPDATE`, `DELETE`, or DDL statement; returns affected row count. |
| `DB.BEGIN()` | 0 | `BOOLEAN` | Starts an explicit transaction. |
| `DB.COMMIT()` | 0 | `BOOLEAN` | Commits the active transaction. |
| `DB.ROLLBACK()` | 0 | `BOOLEAN` | Rolls back the active transaction. |
| `DB.TABLES()` | 0 | `LIST` | Sorted list of user table names. |
| `DB.SCHEMA(table)` | 1 | `LIST` of `MAP` | Column metadata (`name`, `type`, `notnull`, `primary_key`, `default`) for a validated table identifier. |
| `DB.USE(alias)` | 1 | `BOOLEAN` | Switches active connection to an explicitly pre-configured named alias. |
| `DB.CONNECTIONS()` | 0 | `LIST` | Sorted list of configured connection aliases (never returns DSNs or passwords). |
| `DB.STATUS()` | 0 | `MAP` | Active connection status (`connection`, `engine`, `connected`, `in_transaction`, `read_only`, `timeout_sec`). |

## Adapters

1. **`SQLiteAdapter` (concrete, default)**: Uses Python's `sqlite3` with `?` parameter binding, explicit transaction control (`isolation_level=None`), `PRAGMA foreign_keys = ON`, `busy_timeout`, and a `set_progress_handler` query deadline timer. In the isolated execution sandbox (`POST /api/execute` with `permissions: ["db"]`), each run receives an ephemeral in-memory `:memory:` SQLite database with zero host disk access.
2. **`PostgreSQLAdapter` (optional)**: Prepared for `psycopg` / `psycopg2` using host-configured `postgresql://` DSNs and safe `?` → `%s` placeholder translation outside string literals and comments. Raises structured `[DB_DRIVER_UNAVAILABLE]` if the optional driver is not installed.
3. **`MySQLAdapter` (optional)**: Prepared for `mysql.connector` / `pymysql` using host-configured `mysql://` DSNs and the same parameterized contract.

## Security Guarantees

- **No credentials in DPL source code**: Programs select only pre-registered connection aliases (`DB.USE("alias")`). DSNs and file paths are never exposed in return values or sanitized error messages.
- **Parameterized queries only**: All bound values are validated as scalar primitives (`STRING`, `NUMBER`, `BOOLEAN`, `NULL`).
- **Single-statement enforcement**: Stacked statements (e.g. `SELECT 1; DROP TABLE students`) are rejected with `[DB_MULTI_STATEMENT_BLOCKED]`.
- **Blocked directives**: `ATTACH`, `DETACH`, `load_extension()`, `PRAGMA writable_schema`, `VACUUM INTO`, `INTO OUTFILE`, and `LOAD DATA` are blocked.
- **Standalone exports**: `web-es2022` and `android-kotlin` backends reject `IMPORT DB` at compile time so database credentials are never shipped inside client bundles.
