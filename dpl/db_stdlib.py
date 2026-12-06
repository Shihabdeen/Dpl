"""Secure Database Engine & Standard Library (`IMPORT DB`) for Dolphin Language — Phase 7.

Implements `dpl.extensions.DatabaseLibraryInterface` with:
  - Concrete `SQLiteAdapter` (in-memory or explicitly configured SQLite database)
  - Optional `PostgreSQLAdapter` (prepared for `psycopg` / `psycopg2` when installed)
  - Optional `MySQLAdapter` (prepared for `mysql.connector` / `pymysql` when installed)
  - `DatabaseManager` managing named, explicitly configured connections
  - Strict parameterized query enforcement (`?` placeholders)
  - Single-statement validation (blocks stacked multi-statement SQL injection)
  - Forbidden directive blocking (`ATTACH`, `DETACH`, `LOAD_EXTENSION`, `VACUUM INTO`, etc.)
  - Connection & query execution timeouts (`sqlite3` timeout + progress handler deadline)
  - Explicit transactions (`BEGIN`, `COMMIT`, `ROLLBACK`)
  - Safe schema inspection (`TABLES`, `SCHEMA`)
  - Permission-gated access (`"db"` runtime permission required; denied by default)
  - Zero database credentials exposed to DPL source code

Note: `sqlite3` is imported at module load time so it remains compatible with the
PEP 578 `sys.addaudithook()` sandbox installed by `dpl.sandbox.apply_sandbox()`.
"""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
import re
import sqlite3
import time
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

from .errors import DPLRuntimeError
from .extensions import DatabaseLibraryInterface

DB_STDLIB_VERSION = "0.7.0"

DEFAULT_DB_TIMEOUT_SEC = 2.0
DEFAULT_MAX_ROWS = 1_000
DEFAULT_MAX_QUERIES_PER_RUN = 500
MAX_SQL_LENGTH = 8_192
MAX_PARAMS_PER_QUERY = 128

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_CONN_ALIAS_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,31}$")

_READ_ONLY_PREFIXES: FrozenSet[str] = frozenset({"SELECT", "WITH", "EXPLAIN"})
_WRITE_PREFIXES: FrozenSet[str] = frozenset(
    {"INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER"}
)
_FORBIDDEN_SQL_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bATTACH\b", re.IGNORECASE), "ATTACH DATABASE is blocked inside DPL."),
    (re.compile(r"\bDETACH\b", re.IGNORECASE), "DETACH DATABASE is blocked inside DPL."),
    (re.compile(r"\bLOAD_EXTENSION\s*\(", re.IGNORECASE), "load_extension() is blocked inside DPL."),
    (re.compile(r"\bPRAGMA\s+WRITABLE_SCHEMA\b", re.IGNORECASE), "PRAGMA writable_schema is blocked."),
    (re.compile(r"\bVACUUM\s+INTO\b", re.IGNORECASE), "VACUUM INTO file export is blocked."),
    (re.compile(r"\bINTO\s+OUTFILE\b", re.IGNORECASE), "INTO OUTFILE is blocked."),
    (re.compile(r"\bLOAD\s+DATA\b", re.IGNORECASE), "LOAD DATA is blocked."),
)


class DPLDatabaseError(DPLRuntimeError):
    """Structured database runtime error carrying an explicit machine-readable code."""

    def __init__(
        self,
        code: str,
        message: str,
        line: int = 1,
        column: int = 1,
        hint: Optional[str] = None,
    ) -> None:
        self.code = code
        super().__init__(f"[{code}] {message}", line=line, column=column, hint=hint)

    def to_structured_dict(self) -> Dict[str, Any]:
        return {
            "__dpl_error__": True,
            "code": self.code,
            "message": self.message,
            "line": self.line,
            "column": self.column,
            "hint": self.hint or "",
        }


@dataclass(frozen=True)
class DBConnectionConfig:
    """Host-supplied, explicit database connection configuration.

    Credentials/DSNs live strictly in host code or environment variables and are
    never returned to DPL programs.
    """

    name: str
    engine: str = "sqlite"  # "sqlite" | "postgresql" | "mysql"
    dsn: str = ":memory:"
    timeout_sec: float = DEFAULT_DB_TIMEOUT_SEC
    read_only: bool = False
    max_rows: int = DEFAULT_MAX_ROWS
    max_queries: int = DEFAULT_MAX_QUERIES_PER_RUN

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not _CONN_ALIAS_RE.match(self.name):
            raise DPLDatabaseError(
                "DB_CONFIG_ERROR",
                f"Invalid connection alias {self.name!r}. Use alphanumeric/underscore names.",
            )
        if self.engine not in ("sqlite", "postgresql", "mysql"):
            raise DPLDatabaseError(
                "DB_CONFIG_ERROR",
                f"Unsupported database engine {self.engine!r}. Allowed: sqlite, postgresql, mysql.",
            )
        if not isinstance(self.timeout_sec, (int, float)) or self.timeout_sec <= 0 or self.timeout_sec > 30:
            raise DPLDatabaseError(
                "DB_CONFIG_ERROR",
                "Database timeout_sec must be between 0 and 30 seconds.",
            )
        if not isinstance(self.max_rows, int) or self.max_rows < 1 or self.max_rows > 10_000:
            raise DPLDatabaseError("DB_CONFIG_ERROR", "max_rows must be between 1 and 10,000.")
        if not isinstance(self.max_queries, int) or self.max_queries < 1 or self.max_queries > 10_000:
            raise DPLDatabaseError("DB_CONFIG_ERROR", "max_queries must be between 1 and 10,000.")

    def safe_summary(self, connected: bool, in_transaction: bool) -> Dict[str, Any]:
        """Return public connection metadata without exposing DSNs or credentials."""
        return {
            "connection": self.name,
            "engine": self.engine,
            "connected": connected,
            "in_transaction": in_transaction,
            "read_only": self.read_only,
            "timeout_sec": self.timeout_sec,
        }


def _strip_sql_literals_and_comments(sql: str) -> str:
    """Replace SQL string literals and comments with spaces for safe structural inspection."""
    out: List[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        # Line comment: -- ...
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            while i < n and sql[i] != "\n":
                i += 1
            out.append(" ")
            continue
        # Block comment: /* ... */
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i = min(n, i + 2)
            out.append(" ")
            continue
        # Single-quoted string literal
        if ch == "'":
            i += 1
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            out.append(" '' ")
            continue
        # Double-quoted identifier
        if ch == '"':
            i += 1
            while i < n:
                if sql[i] == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            out.append(' "" ')
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _validate_sql_statement(sql: str, *, mode: str, line: int = 1, column: int = 1) -> str:
    """Validate single-statement SQL, block dangerous directives, and check read/write mode."""
    if not isinstance(sql, str):
        raise DPLDatabaseError("DB_INVALID_SQL", "SQL statement must be a STRING.", line, column)
    stripped = sql.strip()
    if not stripped:
        raise DPLDatabaseError("DB_INVALID_SQL", "SQL statement cannot be empty.", line, column)
    if len(stripped) > MAX_SQL_LENGTH:
        raise DPLDatabaseError(
            "DB_INVALID_SQL",
            f"SQL statement exceeds maximum length of {MAX_SQL_LENGTH} characters.",
            line,
            column,
        )
    if "\x00" in stripped:
        raise DPLDatabaseError("DB_INVALID_SQL", "SQL statement contains invalid null byte.", line, column)

    skeleton = _strip_sql_literals_and_comments(stripped).strip()
    # Allow a single optional trailing semicolon, reject stacked statements
    if skeleton.endswith(";"):
        skeleton_no_trail = skeleton[:-1].strip()
    else:
        skeleton_no_trail = skeleton

    if ";" in skeleton_no_trail:
        raise DPLDatabaseError(
            "DB_MULTI_STATEMENT_BLOCKED",
            "Multiple stacked SQL statements in a single call are not allowed.",
            line,
            column,
            hint="Execute one parameterized statement per DB.QUERY() or DB.EXECUTE() call.",
        )

    for pattern, msg in _FORBIDDEN_SQL_PATTERNS:
        if pattern.search(skeleton_no_trail):
            raise DPLDatabaseError("DB_INVALID_SQL", msg, line, column)

    tokens = skeleton_no_trail.split()
    if not tokens:
        raise DPLDatabaseError("DB_INVALID_SQL", "SQL statement contains no executable command.", line, column)
    keyword = tokens[0].upper()

    if keyword in ("BEGIN", "COMMIT", "ROLLBACK", "SAVEPOINT", "RELEASE"):
        raise DPLDatabaseError(
            "DB_TRANSACTION_ERROR",
            f"Use DB.BEGIN(), DB.COMMIT(), or DB.ROLLBACK() instead of raw '{keyword}'.",
            line,
            column,
        )

    if mode == "query":
        if keyword not in _READ_ONLY_PREFIXES:
            raise DPLDatabaseError(
                "DB_INVALID_SQL",
                f"DB.QUERY() only permits read-only SELECT/WITH/EXPLAIN statements (got '{keyword}').",
                line,
                column,
                hint="Use DB.EXECUTE() for INSERT, UPDATE, DELETE, or DDL mutations.",
            )
    elif mode == "execute":
        if keyword not in _WRITE_PREFIXES:
            raise DPLDatabaseError(
                "DB_INVALID_SQL",
                f"DB.EXECUTE() does not permit '{keyword}' statements.",
                line,
                column,
                hint="Use DB.QUERY() for SELECT queries.",
            )

    return stripped


def _validate_params(params: Sequence[Any], line: int = 1, column: int = 1) -> Tuple[Any, ...]:
    """Validate parameter list contains only scalar SQL-bindable primitives."""
    if not isinstance(params, (list, tuple)):
        raise DPLDatabaseError(
            "DB_PARAM_ERROR",
            "Query parameters must be passed as a LIST (e.g. [1, 'Ada']).",
            line,
            column,
        )
    if len(params) > MAX_PARAMS_PER_QUERY:
        raise DPLDatabaseError(
            "DB_PARAM_ERROR",
            f"Too many query parameters (maximum {MAX_PARAMS_PER_QUERY}).",
            line,
            column,
        )
    bound: List[Any] = []
    for idx, val in enumerate(params):
        if val is None or isinstance(val, (str, int, float, bool)):
            if isinstance(val, bool):
                bound.append(1 if val else 0)
            else:
                bound.append(val)
        else:
            raise DPLDatabaseError(
                "DB_PARAM_ERROR",
                f"Unsupported parameter type at index {idx}: only STRING, NUMBER, BOOLEAN, or NULL are allowed.",
                line,
                column,
            )
    return tuple(bound)


def _convert_qmark_to_percent_s(sql: str) -> str:
    """Convert `?` parameter placeholders to `%s` outside string literals and comments."""
    out: List[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            start = i
            while i < n and sql[i] != "\n":
                i += 1
            out.append(sql[start:i])
            continue
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            start = i
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i = min(n, i + 2)
            out.append(sql[start:i])
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                out.append(sql[i])
                if sql[i] == quote:
                    if i + 1 < n and sql[i + 1] == quote:
                        i += 1
                        out.append(sql[i])
                    else:
                        i += 1
                        break
                i += 1
            continue
        if ch == "?":
            out.append("%s")
            i += 1
            continue
        if ch == "%":
            out.append("%%")
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _normalize_cell(val: Any) -> Any:
    """Normalize DB driver cell values to DPL runtime primitives."""
    if val is None or isinstance(val, (str, int, float, bool)):
        return val
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    return str(val)


def _sanitize_db_error_message(raw: str) -> str:
    """Strip potential file paths or DSN credentials from driver exception messages."""
    cleaned = re.sub(r"[a-zA-Z][a-zA-Z0-9+.-]*://[^\s]+", "<redacted-dsn>", raw)
    cleaned = re.sub(r"/(?:[A-Za-z0-9._-]+/)+[A-Za-z0-9._-]+", "<redacted-path>", cleaned)
    return cleaned[:300]


class DatabaseAdapter(DatabaseLibraryInterface):
    """Extended adapter contract implementing `DatabaseLibraryInterface`."""

    def __init__(self, config: DBConnectionConfig) -> None:
        self.config = config
        self.queries_executed = 0

    def _charge_query(self, line: int = 1, column: int = 1) -> None:
        self.queries_executed += 1
        if self.queries_executed > self.config.max_queries:
            raise DPLDatabaseError(
                "DB_QUERY_LIMIT",
                f"Database query limit ({self.config.max_queries}) exceeded for this run.",
                line,
                column,
            )

    @abstractmethod
    def connect(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def is_connected(self) -> bool: ...

    @abstractmethod
    def in_transaction(self) -> bool: ...

    @abstractmethod
    def begin(self) -> None: ...

    @abstractmethod
    def commit(self) -> None: ...

    @abstractmethod
    def rollback(self) -> None: ...

    @abstractmethod
    def tables(self) -> List[str]: ...

    @abstractmethod
    def table_info(self, table_name: str) -> List[Dict[str, Any]]: ...


class SQLiteAdapter(DatabaseAdapter):
    """Concrete parameterized SQLite adapter with timeout & single-statement guards."""

    def __init__(self, config: DBConnectionConfig) -> None:
        super().__init__(config)
        self._conn: Optional[sqlite3.Connection] = None
        self._in_tx: bool = False

    def connect(self) -> None:
        if self._conn is not None:
            return
        try:
            # isolation_level=None gives explicit, deterministic BEGIN/COMMIT/ROLLBACK control
            uri = self.config.dsn.startswith("file:")
            conn = sqlite3.connect(
                self.config.dsn,
                timeout=self.config.timeout_sec,
                isolation_level=None,
                uri=uri,
                check_same_thread=True,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute(f"PRAGMA busy_timeout = {int(self.config.timeout_sec * 1000)}")
            if self.config.read_only:
                conn.execute("PRAGMA query_only = ON")
            self._conn = conn
            self._in_tx = False
        except sqlite3.Error as err:
            self._conn = None
            raise DPLDatabaseError(
                "DB_CONNECTION_ERROR",
                f"Failed to connect to SQLite database '{self.config.name}': {_sanitize_db_error_message(str(err))}",
            ) from None

    def close(self) -> None:
        if self._conn is not None:
            try:
                if self._in_tx:
                    self._conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            try:
                self._conn.close()
            except sqlite3.Error:
                pass
            self._conn = None
            self._in_tx = False

    def is_connected(self) -> bool:
        return self._conn is not None

    def in_transaction(self) -> bool:
        return self._in_tx

    def _require_conn(self, line: int = 1, column: int = 1) -> sqlite3.Connection:
        if self._conn is None:
            raise DPLDatabaseError(
                "DB_NOT_CONNECTED",
                f"Database connection '{self.config.name}' is not connected.",
                line,
                column,
            )
        return self._conn

    def _run_with_deadline(self, conn: sqlite3.Connection, sql: str, params: Tuple[Any, ...], line: int, col: int) -> sqlite3.Cursor:
        deadline = time.monotonic() + self.config.timeout_sec
        timed_out = False

        def _progress() -> int:
            nonlocal timed_out
            if time.monotonic() > deadline:
                timed_out = True
                return 1  # Interrupt SQLite VM
            return 0

        conn.set_progress_handler(_progress, 1000)
        try:
            return conn.execute(sql, params)
        except sqlite3.OperationalError as err:
            msg = str(err)
            if timed_out or "interrupted" in msg.lower() or "locked" in msg.lower():
                raise DPLDatabaseError(
                    "DB_TIMEOUT",
                    f"Database operation timed out after {self.config.timeout_sec:.2f}s.",
                    line,
                    col,
                ) from None
            if "readonly" in msg.lower():
                raise DPLDatabaseError(
                    "DB_READ_ONLY",
                    "Write operation rejected on read-only database connection.",
                    line,
                    col,
                ) from None
            raise DPLDatabaseError(
                "DB_INVALID_SQL",
                f"SQL error: {_sanitize_db_error_message(msg)}",
                line,
                col,
            ) from None
        except sqlite3.IntegrityError as err:
            raise DPLDatabaseError(
                "DB_INTEGRITY_ERROR",
                f"Constraint violation: {_sanitize_db_error_message(str(err))}",
                line,
                col,
            ) from None
        except sqlite3.ProgrammingError as err:
            raise DPLDatabaseError(
                "DB_PARAM_ERROR",
                f"Parameter binding error: {_sanitize_db_error_message(str(err))}",
                line,
                col,
            ) from None
        except sqlite3.Error as err:
            raise DPLDatabaseError(
                "DB_ERROR",
                f"Database error: {_sanitize_db_error_message(str(err))}",
                line,
                col,
            ) from None
        finally:
            conn.set_progress_handler(None, 0)

    def query(self, sql: str, params: Sequence[Any] = (), *, line: int = 1, column: int = 1) -> List[Dict[str, Any]]:
        """Execute a parameterized read-only query and return list of row dicts."""
        conn = self._require_conn(line, column)
        self._charge_query(line, column)
        clean_sql = _validate_sql_statement(sql, mode="query", line=line, column=column)
        bound = _validate_params(params, line=line, column=column)

        cur = self._run_with_deadline(conn, clean_sql, bound, line, column)
        rows = cur.fetchmany(self.config.max_rows + 1)
        if len(rows) > self.config.max_rows:
            raise DPLDatabaseError(
                "DB_ROW_LIMIT",
                f"Query returned more than {self.config.max_rows:,} rows.",
                line,
                column,
                hint="Add a LIMIT clause to your SELECT query.",
            )
        return [{col_name: _normalize_cell(row[col_name]) for col_name in row.keys()} for row in rows]

    def execute(self, sql: str, params: Sequence[Any] = (), *, line: int = 1, column: int = 1) -> int:
        """Execute a parameterized mutation/DDL statement and return affected row count."""
        conn = self._require_conn(line, column)
        if self.config.read_only:
            raise DPLDatabaseError(
                "DB_READ_ONLY",
                f"Connection '{self.config.name}' is read-only; DB.EXECUTE() is not allowed.",
                line,
                column,
            )
        self._charge_query(line, column)
        clean_sql = _validate_sql_statement(sql, mode="execute", line=line, column=column)
        bound = _validate_params(params, line=line, column=column)

        cur = self._run_with_deadline(conn, clean_sql, bound, line, column)
        return int(cur.rowcount) if cur.rowcount is not None and cur.rowcount >= 0 else 0

    def begin(self, *, line: int = 1, column: int = 1) -> None:
        conn = self._require_conn(line, column)
        if self._in_tx:
            raise DPLDatabaseError("DB_TRANSACTION_ERROR", "A transaction is already active.", line, column)
        conn.execute("BEGIN")
        self._in_tx = True

    def commit(self, *, line: int = 1, column: int = 1) -> None:
        conn = self._require_conn(line, column)
        if not self._in_tx:
            raise DPLDatabaseError("DB_TRANSACTION_ERROR", "No active transaction to commit.", line, column)
        conn.execute("COMMIT")
        self._in_tx = False

    def rollback(self, *, line: int = 1, column: int = 1) -> None:
        conn = self._require_conn(line, column)
        if not self._in_tx:
            raise DPLDatabaseError("DB_TRANSACTION_ERROR", "No active transaction to roll back.", line, column)
        conn.execute("ROLLBACK")
        self._in_tx = False

    def tables(self, *, line: int = 1, column: int = 1) -> List[str]:
        rows = self.query(
            "SELECT name FROM sqlite_master WHERE type = ? AND name NOT LIKE ? ORDER BY name ASC",
            ["table", "sqlite_%"],
            line=line,
            column=column,
        )
        return [str(r["name"]) for r in rows]

    def table_info(self, table_name: str, *, line: int = 1, column: int = 1) -> List[Dict[str, Any]]:
        conn = self._require_conn(line, column)
        if not isinstance(table_name, str) or not _IDENT_RE.match(table_name):
            raise DPLDatabaseError(
                "DB_INVALID_SQL",
                f"Invalid table name {table_name!r}. Table identifiers must match [A-Za-z_][A-Za-z0-9_]*.",
                line,
                column,
            )
        self._charge_query(line, column)
        # Table name verified strictly against _IDENT_RE above
        cur = self._run_with_deadline(conn, f'PRAGMA table_info("{table_name}")', (), line, column)
        rows = cur.fetchall()
        return [
            {
                "name": str(r["name"]),
                "type": str(r["type"]),
                "notnull": bool(r["notnull"]),
                "primary_key": bool(r["pk"]),
                "default": _normalize_cell(r["dflt_value"]),
            }
            for r in rows
        ]


class _OptionalRemoteSQLAdapter(DatabaseAdapter):
    """Base for optional PostgreSQL / MySQL adapters using injected or installed drivers."""

    driver_names: Tuple[str, ...] = ()
    engine_label: str = "SQL"

    def __init__(self, config: DBConnectionConfig, driver_module: Optional[Any] = None) -> None:
        super().__init__(config)
        self._driver = driver_module
        self._conn: Optional[Any] = None
        self._in_tx: bool = False

    def is_connected(self) -> bool:
        return self._conn is not None

    def in_transaction(self) -> bool:
        return self._in_tx

    def _require_driver(self) -> Any:
        if self._driver is not None:
            return self._driver
        names = " or ".join(self.driver_names)
        raise DPLDatabaseError(
            "DB_DRIVER_UNAVAILABLE",
            f"Optional {self.engine_label} driver ({names}) is not installed or configured.",
            hint=f"Install {self.driver_names[0]} and configure a named connection on the host server.",
        )

    def _require_conn(self, line: int = 1, column: int = 1) -> Any:
        if self._conn is None:
            raise DPLDatabaseError(
                "DB_NOT_CONNECTED",
                f"{self.engine_label} connection '{self.config.name}' is not connected.",
                line,
                column,
            )
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            try:
                if self._in_tx:
                    self._conn.rollback()
            except Exception:
                pass
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None
            self._in_tx = False

    def query(self, sql: str, params: Sequence[Any] = (), *, line: int = 1, column: int = 1) -> List[Dict[str, Any]]:
        conn = self._require_conn(line, column)
        self._charge_query(line, column)
        clean_sql = _validate_sql_statement(sql, mode="query", line=line, column=column)
        bound = _validate_params(params, line=line, column=column)
        pg_sql = _convert_qmark_to_percent_s(clean_sql)
        cur = conn.cursor()
        try:
            cur.execute(pg_sql, bound)
            cols = [desc[0] for desc in (cur.description or ())]
            rows = cur.fetchmany(self.config.max_rows + 1)
            if len(rows) > self.config.max_rows:
                raise DPLDatabaseError("DB_ROW_LIMIT", f"Query exceeded {self.config.max_rows:,} row limit.", line, column)
            return [{c: _normalize_cell(v) for c, v in zip(cols, row)} for row in rows]
        except DPLDatabaseError:
            raise
        except Exception as err:
            raise DPLDatabaseError(
                "DB_ERROR",
                f"{self.engine_label} query error: {_sanitize_db_error_message(str(err))}",
                line,
                column,
            ) from None
        finally:
            cur.close()

    def execute(self, sql: str, params: Sequence[Any] = (), *, line: int = 1, column: int = 1) -> int:
        conn = self._require_conn(line, column)
        if self.config.read_only:
            raise DPLDatabaseError("DB_READ_ONLY", f"Connection '{self.config.name}' is read-only.", line, column)
        self._charge_query(line, column)
        clean_sql = _validate_sql_statement(sql, mode="execute", line=line, column=column)
        bound = _validate_params(params, line=line, column=column)
        pg_sql = _convert_qmark_to_percent_s(clean_sql)
        cur = conn.cursor()
        try:
            cur.execute(pg_sql, bound)
            affected = int(cur.rowcount) if cur.rowcount is not None and cur.rowcount >= 0 else 0
            if not self._in_tx:
                conn.commit()
            return affected
        except DPLDatabaseError:
            raise
        except Exception as err:
            if not self._in_tx:
                try:
                    conn.rollback()
                except Exception:
                    pass
            raise DPLDatabaseError(
                "DB_ERROR",
                f"{self.engine_label} execute error: {_sanitize_db_error_message(str(err))}",
                line,
                column,
            ) from None
        finally:
            cur.close()

    def begin(self, *, line: int = 1, column: int = 1) -> None:
        self._require_conn(line, column)
        if self._in_tx:
            raise DPLDatabaseError("DB_TRANSACTION_ERROR", "A transaction is already active.", line, column)
        self._in_tx = True

    def commit(self, *, line: int = 1, column: int = 1) -> None:
        conn = self._require_conn(line, column)
        if not self._in_tx:
            raise DPLDatabaseError("DB_TRANSACTION_ERROR", "No active transaction to commit.", line, column)
        conn.commit()
        self._in_tx = False

    def rollback(self, *, line: int = 1, column: int = 1) -> None:
        conn = self._require_conn(line, column)
        if not self._in_tx:
            raise DPLDatabaseError("DB_TRANSACTION_ERROR", "No active transaction to roll back.", line, column)
        conn.rollback()
        self._in_tx = False


class PostgreSQLAdapter(_OptionalRemoteSQLAdapter):
    """Optional parameterized PostgreSQL adapter (psycopg / psycopg2)."""

    driver_names = ("psycopg", "psycopg2")
    engine_label = "PostgreSQL"

    def connect(self) -> None:
        if self._conn is not None:
            return
        if not self.config.dsn or not self.config.dsn.startswith(("postgres://", "postgresql://")):
            raise DPLDatabaseError(
                "DB_CONNECTION_ERROR",
                "PostgreSQL connection requires an explicitly configured postgres:// or postgresql:// DSN on the host.",
            )
        driver = self._require_driver()
        try:
            self._conn = driver.connect(self.config.dsn, connect_timeout=max(1, int(self.config.timeout_sec)))
        except Exception as err:
            raise DPLDatabaseError(
                "DB_CONNECTION_ERROR",
                f"PostgreSQL connection failed: {_sanitize_db_error_message(str(err))}",
            ) from None

    def tables(self, *, line: int = 1, column: int = 1) -> List[str]:
        rows = self.query(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = ? ORDER BY table_name ASC",
            ["public"],
            line=line,
            column=column,
        )
        return [str(r["table_name"]) for r in rows]

    def table_info(self, table_name: str, *, line: int = 1, column: int = 1) -> List[Dict[str, Any]]:
        if not isinstance(table_name, str) or not _IDENT_RE.match(table_name):
            raise DPLDatabaseError("DB_INVALID_SQL", f"Invalid table name {table_name!r}.", line, column)
        rows = self.query(
            "SELECT column_name, data_type, is_nullable, column_default "
            "FROM information_schema.columns WHERE table_schema = ? AND table_name = ? ORDER BY ordinal_position ASC",
            ["public", table_name],
            line=line,
            column=column,
        )
        return [
            {
                "name": str(r["column_name"]),
                "type": str(r["data_type"]),
                "notnull": str(r["is_nullable"]).upper() == "NO",
                "primary_key": False,
                "default": r["column_default"],
            }
            for r in rows
        ]


class MySQLAdapter(_OptionalRemoteSQLAdapter):
    """Optional parameterized MySQL adapter (mysql.connector / pymysql)."""

    driver_names = ("mysql.connector", "pymysql")
    engine_label = "MySQL"

    def connect(self) -> None:
        if self._conn is not None:
            return
        if not self.config.dsn or not self.config.dsn.startswith("mysql://"):
            raise DPLDatabaseError(
                "DB_CONNECTION_ERROR",
                "MySQL connection requires an explicitly configured mysql:// DSN on the host.",
            )
        driver = self._require_driver()
        try:
            self._conn = driver.connect(dsn=self.config.dsn, connection_timeout=max(1, int(self.config.timeout_sec)))
        except Exception as err:
            raise DPLDatabaseError(
                "DB_CONNECTION_ERROR",
                f"MySQL connection failed: {_sanitize_db_error_message(str(err))}",
            ) from None

    def tables(self, *, line: int = 1, column: int = 1) -> List[str]:
        rows = self.query(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE() ORDER BY table_name ASC",
            [],
            line=line,
            column=column,
        )
        return [str(r["table_name"]) for r in rows]

    def table_info(self, table_name: str, *, line: int = 1, column: int = 1) -> List[Dict[str, Any]]:
        if not isinstance(table_name, str) or not _IDENT_RE.match(table_name):
            raise DPLDatabaseError("DB_INVALID_SQL", f"Invalid table name {table_name!r}.", line, column)
        rows = self.query(
            "SELECT column_name, data_type, is_nullable, column_key, column_default "
            "FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = ? ORDER BY ordinal_position ASC",
            [table_name],
            line=line,
            column=column,
        )
        return [
            {
                "name": str(r["column_name"]),
                "type": str(r["data_type"]),
                "notnull": str(r["is_nullable"]).upper() == "NO",
                "primary_key": str(r["column_key"]).upper() == "PRI",
                "default": r["column_default"],
            }
            for r in rows
        ]


def create_adapter(config: DBConnectionConfig) -> DatabaseAdapter:
    if config.engine == "sqlite":
        return SQLiteAdapter(config)
    if config.engine == "postgresql":
        return PostgreSQLAdapter(config)
    if config.engine == "mysql":
        return MySQLAdapter(config)
    raise DPLDatabaseError("DB_CONFIG_ERROR", f"Unsupported engine {config.engine!r}.")


class DatabaseManager:
    """Manages explicitly configured, named database connections for a DPL run."""

    def __init__(self, adapters: Optional[Dict[str, DatabaseAdapter]] = None, default_name: str = "default") -> None:
        self._adapters: Dict[str, DatabaseAdapter] = {}
        self._active_name: Optional[str] = None
        if adapters:
            for alias, adapter in adapters.items():
                self.register(alias, adapter)
            if default_name in self._adapters:
                self._active_name = default_name
            else:
                self._active_name = next(iter(self._adapters))

    @classmethod
    def with_memory_sqlite(
        cls,
        *,
        alias: str = "default",
        timeout_sec: float = DEFAULT_DB_TIMEOUT_SEC,
        read_only: bool = False,
        max_rows: int = DEFAULT_MAX_ROWS,
    ) -> "DatabaseManager":
        cfg = DBConnectionConfig(
            name=alias,
            engine="sqlite",
            dsn=":memory:",
            timeout_sec=timeout_sec,
            read_only=read_only,
            max_rows=max_rows,
        )
        adapter = SQLiteAdapter(cfg)
        adapter.connect()
        return cls(adapters={alias: adapter}, default_name=alias)

    def register(self, alias: str, adapter: DatabaseAdapter) -> None:
        if not isinstance(alias, str) or not _CONN_ALIAS_RE.match(alias):
            raise DPLDatabaseError("DB_CONFIG_ERROR", f"Invalid connection alias {alias!r}.")
        self._adapters[alias] = adapter
        if self._active_name is None:
            self._active_name = alias

    def list_connections(self) -> List[str]:
        return sorted(self._adapters.keys())

    def use(self, alias: str, *, line: int = 1, column: int = 1) -> bool:
        if not isinstance(alias, str) or alias not in self._adapters:
            raise DPLDatabaseError(
                "DB_NOT_CONNECTED",
                f"No explicitly configured database connection named {alias!r}.",
                line,
                column,
                hint="Only host-configured connection aliases may be selected.",
            )
        adapter = self._adapters[alias]
        if not adapter.is_connected():
            adapter.connect()
        self._active_name = alias
        return True

    def active(self, *, line: int = 1, column: int = 1) -> DatabaseAdapter:
        if self._active_name is None or self._active_name not in self._adapters:
            raise DPLDatabaseError(
                "DB_NOT_CONNECTED",
                "No database connection is configured for this execution.",
                line,
                column,
                hint="Configure an explicit connection and grant the 'db' permission.",
            )
        adapter = self._adapters[self._active_name]
        if not adapter.is_connected():
            adapter.connect()
        return adapter

    def status(self, *, line: int = 1, column: int = 1) -> Dict[str, Any]:
        if self._active_name is None or self._active_name not in self._adapters:
            return {
                "connection": "",
                "engine": "",
                "connected": False,
                "in_transaction": False,
                "read_only": False,
                "timeout_sec": 0,
            }
        adapter = self._adapters[self._active_name]
        return adapter.config.safe_summary(adapter.is_connected(), adapter.in_transaction())

    def close_all(self) -> None:
        for adapter in self._adapters.values():
            adapter.close()


DB_OPERATIONS: Dict[str, Tuple[int, int, str]] = {
    "QUERY": (1, 2, "Executes a parameterized read-only SQL query and returns a LIST of row MAPs."),
    "QUERY_ONE": (1, 2, "Executes a parameterized read-only SQL query and returns the first row MAP or NULL."),
    "EXECUTE": (1, 2, "Executes a parameterized INSERT/UPDATE/DELETE/DDL statement and returns affected row count."),
    "BEGIN": (0, 0, "Begins an explicit database transaction."),
    "COMMIT": (0, 0, "Commits the active database transaction."),
    "ROLLBACK": (0, 0, "Rolls back the active database transaction."),
    "TABLES": (0, 0, "Returns a sorted LIST of user table names in the active database."),
    "SCHEMA": (1, 1, "Returns column metadata MAPs for the given validated table name."),
    "USE": (1, 1, "Switches to an explicitly pre-configured named connection alias."),
    "CONNECTIONS": (0, 0, "Returns sorted LIST of configured connection alias names (never credentials)."),
    "STATUS": (0, 0, "Returns active connection status metadata (never credentials or DSNs)."),
}
