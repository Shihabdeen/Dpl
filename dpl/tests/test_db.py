"""Comprehensive unit & security tests for DPL Phase 7 Database Engine (`IMPORT DB`)."""

import json
import os
import subprocess
import sys
import unittest
from typing import Any, List, Optional, Tuple

from dpl.android_backend import compile_to_android_project
from dpl.cli import compile_and_run
from dpl.db_stdlib import (
    DBConnectionConfig,
    DPLDatabaseError,
    DatabaseManager,
    MySQLAdapter,
    PostgreSQLAdapter,
    SQLiteAdapter,
    _convert_qmark_to_percent_s,
)
from dpl.extensions import DatabaseLibraryInterface
from dpl.web_backend import compile_to_web_project

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CLI_PATH = os.path.join(REPO_ROOT, "dpl", "cli.py")


class _FakeRemoteCursor:
    def __init__(self, log: List[Tuple[str, Tuple[Any, ...]]]) -> None:
        self._log = log
        self.description = [("id",), ("name",)]
        self.rowcount = 1

    def execute(self, sql: str, params: Tuple[Any, ...]) -> None:
        self._log.append((sql, params))

    def fetchmany(self, _n: int) -> List[Tuple[Any, ...]]:
        return [(1, "Ada")]

    def close(self) -> None:
        pass


class _FakeRemoteConn:
    def __init__(self, log: List[Tuple[str, Tuple[Any, ...]]]) -> None:
        self._log = log
        self.committed = 0
        self.rolled_back = 0
        self.closed = False

    def cursor(self) -> _FakeRemoteCursor:
        return _FakeRemoteCursor(self._log)

    def commit(self) -> None:
        self.committed += 1

    def rollback(self) -> None:
        self.rolled_back += 1

    def close(self) -> None:
        self.closed = True


class _FakeDriver:
    def __init__(self, log: List[Tuple[str, Tuple[Any, ...]]]) -> None:
        self._log = log
        self.last_conn: Optional[_FakeRemoteConn] = None

    def connect(self, *_args: Any, **_kwargs: Any) -> _FakeRemoteConn:
        self.last_conn = _FakeRemoteConn(self._log)
        return self.last_conn


class TestDPLDatabaseEngine(unittest.TestCase):
    def _run_both_modes(
        self,
        code: str,
        *,
        permissions: Optional[List[str]] = None,
        expect_ok: bool = True,
    ) -> dict:
        ast_res = compile_and_run(code, permissions=permissions or [], include_artifacts=False, mode="ast")
        vm_res = compile_and_run(code, permissions=permissions or [], include_artifacts=False, mode="vm")
        self.assertEqual(ast_res["ok"], expect_ok, f"AST unexpected: {ast_res['errors']}")
        self.assertEqual(vm_res["ok"], expect_ok, f"VM unexpected: {vm_res['errors']}")
        if expect_ok:
            self.assertEqual(ast_res["output"], vm_res["output"])
        else:
            self.assertEqual(ast_res["errors"][0]["message"], vm_res["errors"][0]["message"])
        return vm_res

    def test_01_implements_database_library_interface(self) -> None:
        cfg = DBConnectionConfig(name="default", engine="sqlite", dsn=":memory:")
        adapter = SQLiteAdapter(cfg)
        self.assertIsInstance(adapter, DatabaseLibraryInterface)
        adapter.connect()
        try:
            self.assertTrue(adapter.is_connected())
            adapter.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)", [])
            self.assertEqual(adapter.execute("INSERT INTO t (id, v) VALUES (?, ?)", [1, "x"]), 1)
            self.assertEqual(adapter.query("SELECT id, v FROM t WHERE id = ?", [1]), [{"id": 1, "v": "x"}])
        finally:
            adapter.close()
            self.assertFalse(adapter.is_connected())

    def test_02_crud_select_insert_update_delete_parity(self) -> None:
        code = """DOLPHIN 1.0
APP "StudentCRUD"
IMPORT DB

START {
  DB.EXECUTE("CREATE TABLE students (id INTEGER PRIMARY KEY, name TEXT NOT NULL, gpa REAL)", [])
  LET ins1 = DB.EXECUTE("INSERT INTO students (id, name, gpa) VALUES (?, ?, ?)", [1, "Ada", 4.0])
  LET ins2 = DB.EXECUTE("INSERT INTO students (id, name, gpa) VALUES (?, ?, ?)", [2, "Alan", 3.9])
  PRINT "inserted:", ins1, ins2

  LET one = DB.QUERY_ONE("SELECT name, gpa FROM students WHERE id = ?", [1])
  PRINT "one:", one["name"], one["gpa"]

  LET missing = DB.QUERY_ONE("SELECT name FROM students WHERE id = ?", [999])
  PRINT "missing:", missing

  LET upd = DB.EXECUTE("UPDATE students SET gpa = ? WHERE id = ?", [3.95, 2])
  PRINT "updated:", upd

  LET rows = DB.QUERY("SELECT id, name, gpa FROM students ORDER BY id ASC", [])
  PRINT "count:", LEN(rows), rows[1]["name"], rows[1]["gpa"]

  LET deleted = DB.EXECUTE("DELETE FROM students WHERE id = ?", [1])
  PRINT "deleted:", deleted

  LET remaining = DB.QUERY("SELECT name FROM students")
  PRINT "remaining:", LEN(remaining), remaining[0]["name"]
}"""
        res = self._run_both_modes(code, permissions=["db"])
        self.assertEqual(
            res["output"],
            [
                "inserted: 1 1",
                "one: Ada 4",
                "missing: NULL",
                "updated: 1",
                "count: 2 Alan 3.95",
                "deleted: 1",
                "remaining: 1 Alan",
            ],
        )

    def test_03_transaction_commit_and_rollback(self) -> None:
        code = """DOLPHIN 1.0
APP "TxDemo"
IMPORT DB

START {
  DB.EXECUTE("CREATE TABLE accounts (id INTEGER PRIMARY KEY, balance INTEGER)", [])
  DB.EXECUTE("INSERT INTO accounts (id, balance) VALUES (?, ?)", [1, 100])

  DB.BEGIN()
  LET st1 = DB.STATUS()
  PRINT "in_tx:", st1["in_transaction"]
  DB.EXECUTE("UPDATE accounts SET balance = ? WHERE id = ?", [50, 1])
  DB.ROLLBACK()

  LET afterRollback = DB.QUERY_ONE("SELECT balance FROM accounts WHERE id = ?", [1])
  PRINT "after_rollback:", afterRollback["balance"]

  DB.BEGIN()
  DB.EXECUTE("UPDATE accounts SET balance = ? WHERE id = ?", [250, 1])
  DB.COMMIT()

  LET afterCommit = DB.QUERY_ONE("SELECT balance FROM accounts WHERE id = ?", [1])
  PRINT "after_commit:", afterCommit["balance"]
}"""
        res = self._run_both_modes(code, permissions=["db"])
        self.assertEqual(
            res["output"],
            [
                "in_tx: TRUE",
                "after_rollback: 100",
                "after_commit: 250",
            ],
        )

    def test_04_schema_inspection_and_connections_metadata(self) -> None:
        code = """DOLPHIN 1.0
APP "SchemaDemo"
IMPORT DB

START {
  DB.EXECUTE("CREATE TABLE courses (code TEXT PRIMARY KEY, title TEXT NOT NULL, credits INTEGER)", [])
  DB.EXECUTE("CREATE TABLE students (id INTEGER PRIMARY KEY, name TEXT)", [])
  PRINT "tables:", DB.TABLES()

  LET cols = DB.SCHEMA("courses")
  PRINT "col_count:", LEN(cols), cols[0]["name"], cols[0]["primary_key"], cols[1]["name"], cols[1]["notnull"]

  PRINT "conns:", DB.CONNECTIONS()
  LET st = DB.STATUS()
  PRINT "status:", st["connection"], st["engine"], st["connected"], st["read_only"]
  PRINT "has_dsn:", HAS(st, "dsn")
}"""
        res = self._run_both_modes(code, permissions=["db"])
        self.assertEqual(
            res["output"],
            [
                "tables: [courses, students]",
                "col_count: 3 code TRUE title TRUE",
                "conns: [default]",
                "status: default sqlite TRUE FALSE",
                "has_dsn: FALSE",
            ],
        )

    def test_05_named_connection_switching_explicit_only(self) -> None:
        code = """DOLPHIN 1.0
APP "MultiConn"
IMPORT DB

START {
  DB.EXECUTE("CREATE TABLE a (v TEXT)", [])
  DB.EXECUTE("INSERT INTO a (v) VALUES (?)", ["primary"])
  DB.USE("analytics")
  DB.EXECUTE("CREATE TABLE b (v TEXT)", [])
  DB.EXECUTE("INSERT INTO b (v) VALUES (?)", ["secondary"])
  PRINT DB.CONNECTIONS(), DB.TABLES()
  DB.USE("default")
  PRINT DB.TABLES()
}"""
        a1 = SQLiteAdapter(DBConnectionConfig(name="default", engine="sqlite", dsn=":memory:"))
        a2 = SQLiteAdapter(DBConnectionConfig(name="analytics", engine="sqlite", dsn=":memory:"))
        mgr = DatabaseManager({"default": a1, "analytics": a2})
        try:
            res = compile_and_run(code, permissions=["db"], db_manager=mgr, mode="vm")
            self.assertTrue(res["ok"], res["errors"])
            self.assertEqual(res["output"], ["[analytics, default] [b]", "[a]"])
        finally:
            mgr.close_all()

        # Unknown connection alias must fail
        bad_code = 'DOLPHIN 1.0\nAPP "BadConn"\nIMPORT DB\nSTART {\n  DB.USE("unconfigured")\n}'
        res_bad = self._run_both_modes(bad_code, permissions=["db"], expect_ok=False)
        self.assertIn("DB_NOT_CONNECTED", res_bad["errors"][0]["message"])

    def test_06_sql_injection_attempts_blocked_or_neutralized(self) -> None:
        # 1. Classic tautology injection passed as parameter is treated strictly as literal data
        tautology_code = """DOLPHIN 1.0
APP "SqliParam"
IMPORT DB
START {
  DB.EXECUTE("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT)", [])
  DB.EXECUTE("INSERT INTO users (id, username) VALUES (?, ?)", [1, "admin"])
  LET attacker = "' OR '1'='1"
  LET rows = DB.QUERY("SELECT username FROM users WHERE username = ?", [attacker])
  PRINT "matched:", LEN(rows)
}"""
        res = self._run_both_modes(tautology_code, permissions=["db"])
        self.assertEqual(res["output"], ["matched: 0"])

        # 2. Stacked multi-statement injection blocked
        stacked = """DOLPHIN 1.0
APP "SqliStacked"
IMPORT DB
START {
  DB.EXECUTE("CREATE TABLE users (id INTEGER)", [])
  DB.QUERY("SELECT id FROM users; DROP TABLE users", [])
}"""
        r_stack = self._run_both_modes(stacked, permissions=["db"], expect_ok=False)
        self.assertIn("DB_MULTI_STATEMENT_BLOCKED", r_stack["errors"][0]["message"])

        # 3. Mutation inside DB.QUERY() blocked
        mut_in_query = """DOLPHIN 1.0
APP "MutQuery"
IMPORT DB
START {
  DB.QUERY("DROP TABLE users", [])
}"""
        r_mut = self._run_both_modes(mut_in_query, permissions=["db"], expect_ok=False)
        self.assertIn("DB_INVALID_SQL", r_mut["errors"][0]["message"])

        # 4. Dangerous SQLite ATTACH DATABASE directive blocked
        attach = """DOLPHIN 1.0
APP "Attach"
IMPORT DB
START {
  DB.EXECUTE("ATTACH DATABASE '/tmp/pwn.db' AS pwn", [])
}"""
        r_att = self._run_both_modes(attach, permissions=["db"], expect_ok=False)
        self.assertIn("ATTACH DATABASE is blocked", r_att["errors"][0]["message"])

        # 5. Table identifier injection in DB.SCHEMA() blocked
        schema_inj = """DOLPHIN 1.0
APP "SchemaInj"
IMPORT DB
START {
  DB.SCHEMA("users\\"); DROP TABLE users; --")
}"""
        r_sch = self._run_both_modes(schema_inj, permissions=["db"], expect_ok=False)
        self.assertIn("DB_INVALID_SQL", r_sch["errors"][0]["message"])

    def test_07_invalid_sql_and_param_errors(self) -> None:
        cases = [
            ('DB.QUERY("", [])', "DB_INVALID_SQL"),
            ('DB.QUERY("SELECT * FROM nonexistent_table", [])', "DB_INVALID_SQL"),
            ('DB.QUERY("SELECT ? + ?", [1])', "DB_PARAM_ERROR"),
            ('DB.EXECUTE("BEGIN", [])', "DB_TRANSACTION_ERROR"),
            ("DB.COMMIT()", "DB_TRANSACTION_ERROR"),
            ("DB.ROLLBACK()", "DB_TRANSACTION_ERROR"),
        ]
        for stmt, expected_code in cases:
            with self.subTest(stmt=stmt):
                code = f'DOLPHIN 1.0\nAPP "Err"\nIMPORT DB\nSTART {{\n  {stmt}\n}}'
                res = self._run_both_modes(code, permissions=["db"], expect_ok=False)
                self.assertIn(expected_code, res["errors"][0]["message"])

    def test_08_unauthorized_access_denied_by_default(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "NoPerm"\nIMPORT DB\nSTART {\n  PRINT DB.QUERY("SELECT 1 AS n", [])\n}'
        res = self._run_both_modes(code, permissions=[], expect_ok=False)
        self.assertIn("PERMISSION_DENIED", res["errors"][0]["message"])

    def test_09_read_only_connection_blocks_writes(self) -> None:
        mgr = DatabaseManager.with_memory_sqlite(read_only=True)
        try:
            code = 'DOLPHIN 1.0\nAPP "RO"\nIMPORT DB\nSTART {\n  DB.EXECUTE("CREATE TABLE x (id INT)", [])\n}'
            res = compile_and_run(code, permissions=["db"], db_manager=mgr, mode="ast")
            self.assertFalse(res["ok"])
            self.assertIn("DB_READ_ONLY", res["errors"][0]["message"])
        finally:
            mgr.close_all()

    def test_10_connection_failure_and_sanitized_errors(self) -> None:
        bad_cfg = DBConnectionConfig(
            name="broken",
            engine="sqlite",
            dsn="/nonexistent_dir_xyz_999/secret_folder/test.db",
        )
        adapter = SQLiteAdapter(bad_cfg)
        with self.assertRaises(DPLDatabaseError) as ctx:
            adapter.connect()
        self.assertEqual(ctx.exception.code, "DB_CONNECTION_ERROR")
        self.assertNotIn("secret_folder", ctx.exception.message)

    def test_11_query_timeout_interrupts_runaway_cte(self) -> None:
        cfg = DBConnectionConfig(name="fast_timeout", engine="sqlite", dsn=":memory:", timeout_sec=0.05)
        adapter = SQLiteAdapter(cfg)
        adapter.connect()
        try:
            runaway_sql = (
                "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 50000000) "
                "SELECT SUM(x) FROM cnt"
            )
            with self.assertRaises(DPLDatabaseError) as ctx:
                adapter.query(runaway_sql, [])
            self.assertEqual(ctx.exception.code, "DB_TIMEOUT")
        finally:
            adapter.close()

    def test_12_optional_postgres_and_mysql_adapters(self) -> None:
        # Placeholder conversion skips string literals & escapes literal `%`
        converted = _convert_qmark_to_percent_s("SELECT '?' AS q, name FROM users WHERE id = ? AND tag LIKE '100%'")
        self.assertEqual(converted, "SELECT '?' AS q, name FROM users WHERE id = %s AND tag LIKE '100%'")

        pg_cfg = DBConnectionConfig(name="pg", engine="postgresql", dsn="postgresql://u:p@host:5432/db")
        my_cfg = DBConnectionConfig(name="my", engine="mysql", dsn="mysql://u:p@host:3306/db")

        # Missing optional driver raises clean DB_DRIVER_UNAVAILABLE
        with self.assertRaises(DPLDatabaseError) as pg_err:
            PostgreSQLAdapter(pg_cfg).connect()
        self.assertEqual(pg_err.exception.code, "DB_DRIVER_UNAVAILABLE")

        with self.assertRaises(DPLDatabaseError) as my_err:
            MySQLAdapter(my_cfg).connect()
        self.assertEqual(my_err.exception.code, "DB_DRIVER_UNAVAILABLE")

        # Works cleanly with injected DB-API driver (parameterized, transactions)
        log: List[Tuple[str, Tuple[Any, ...]]] = []
        driver = _FakeDriver(log)
        pg = PostgreSQLAdapter(pg_cfg, driver_module=driver)
        pg.connect()
        rows = pg.query("SELECT id, name FROM students WHERE id = ?", [1])
        self.assertEqual(rows, [{"id": 1, "name": "Ada"}])
        self.assertEqual(log[0], ("SELECT id, name FROM students WHERE id = %s", (1,)))
        pg.begin()
        pg.execute("UPDATE students SET name = ? WHERE id = ?", ["Grace", 1])
        pg.rollback()
        self.assertEqual(driver.last_conn.rolled_back, 1)  # type: ignore[union-attr]
        pg.close()

    def test_13_web_and_android_backends_reject_import_db(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "DbClient"\nIMPORT DB\nSTART {\n  PRINT DB.TABLES()\n}'
        self.assertFalse(compile_to_web_project(code)["ok"])
        self.assertFalse(compile_to_android_project(code)["ok"])

    def test_14_isolated_cli_subprocess_with_audit_hook(self) -> None:
        code = """DOLPHIN 1.0
APP "SandboxedDB"
IMPORT DB
START {
  DB.EXECUTE("CREATE TABLE students (id INTEGER PRIMARY KEY, name TEXT)", [])
  DB.EXECUTE("INSERT INTO students (id, name) VALUES (?, ?)", [1, "Ada"])
  LET res = DB.QUERY("SELECT name FROM students WHERE id = ?", [1])
  PRINT res[0]["name"]
}"""
        payload = json.dumps({"code": code, "inputs": [], "mode": "vm", "permissions": ["db"]})
        proc = subprocess.run(
            [sys.executable, "-I", "-B", CLI_PATH],
            input=payload,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"], data.get("errors"))
        self.assertEqual(data["output"], ["Ada"])


if __name__ == "__main__":
    unittest.main()
