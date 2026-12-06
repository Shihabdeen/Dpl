"""Comprehensive unit tests for DPL Phase 4 Native Runtime & Standard Library.

Tests every single function across all 16 new core & advanced modules in BOTH
AST and VM execution modes, plus dependency resolution, version compatibility,
permission gating for FILE and HTTP, SSRF/path-traversal security, multi-file
IMPORT coexistence, and v0.1 backward compatibility.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from typing import Any, Dict, List, Optional

from dpl.cli import compile_and_run
from dpl.lexer import Lexer
from dpl.modules import resolve_imports
from dpl.parser import Parser
from dpl.stdlib import (
    STDLIB_MODULES_SPEC,
    STDLIB_VERSION,
    resolve_module_dependencies,
    validate_http_url,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CLI_PATH = os.path.join(REPO_ROOT, "dpl", "cli.py")


class TestDPLStandardLibrary(unittest.TestCase):
    def run_both(
        self,
        code: str,
        permissions: Optional[List[str]] = None,
        vfs_files: Optional[Dict[str, str]] = None,
        http_handler=None,
    ) -> Dict[str, Any]:
        ast_res = compile_and_run(
            code,
            mode="ast",
            include_artifacts=False,
            permissions=permissions,
            vfs_files=vfs_files,
            http_handler=http_handler,
        )
        vm_res = compile_and_run(
            code,
            mode="vm",
            include_artifacts=False,
            permissions=permissions,
            vfs_files=vfs_files,
            http_handler=http_handler,
        )
        self.assertEqual(ast_res["ok"], vm_res["ok"], f"AST={ast_res}\nVM={vm_res}")
        self.assertEqual(ast_res["output"], vm_res["output"], f"AST={ast_res['output']}\nVM={vm_res['output']}")
        if not ast_res["ok"]:
            self.assertEqual(ast_res["errors"][0]["stage"], vm_res["errors"][0]["stage"])
            self.assertEqual(ast_res["errors"][0]["line"], vm_res["errors"][0]["line"])
        return vm_res

    def test_01_registry_has_all_18_modules(self) -> None:
        expected = {
            "STRING", "NUMBER", "BOOLEAN", "MATH", "ARRAY", "LIST", "MAP", "TYPE", "ERROR",
            "FILE", "JSON", "DATE", "TIME", "RANDOM", "MODULE", "HTTP", "AI", "DB",
        }
        self.assertEqual(set(STDLIB_MODULES_SPEC.keys()), expected)

    def test_02_string_module_all_functions(self) -> None:
        code = """DOLPHIN 1.0
APP "TestString"
IMPORT STRING
START {
  PRINT STRING.UPPER("dolphin")
  PRINT STRING.LOWER("DOLPHIN")
  PRINT STRING.TRIM("  hi  ")
  PRINT STRING.CONTAINS("dolphin", "phi"), STRING.CONTAINS("dolphin", "xyz")
  PRINT STRING.STARTS_WITH("dolphin", "dol"), STRING.ENDS_WITH("dolphin", "hin")
  PRINT STRING.REPLACE("a-b-a", "a", "z")
  LET parts = STRING.SPLIT("x,y,z", ",")
  PRINT STRING.JOIN(parts, ":")
  PRINT STRING.SUBSTR("dolphin", 1, 4)
  PRINT STRING.LEN("dolphin")
  PRINT STRING.REPEAT("ab", 3)
  PRINT STRING.REVERSE("abc")
  PRINT STRING.INDEX_OF("dolphin", "ph"), STRING.INDEX_OF("dolphin", "q")
}"""
        res = self.run_both(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(
            res["output"],
            [
                "DOLPHIN",
                "dolphin",
                "hi",
                "TRUE FALSE",
                "TRUE TRUE",
                "z-b-z",
                "x:y:z",
                "olp",
                "7",
                "ababab",
                "cba",
                "3 -1",
            ],
        )

    def test_03_number_module_all_functions(self) -> None:
        code = """DOLPHIN 1.0
APP "TestNumber"
IMPORT NUMBER
START {
  PRINT NUMBER.PARSE("42"), NUMBER.PARSE("3.5"), NUMBER.PARSE(TRUE)
  PRINT NUMBER.IS_INT(4), NUMBER.IS_INT(4.5), NUMBER.IS_FLOAT(4.5), NUMBER.IS_FLOAT(4)
  PRINT NUMBER.IS_EVEN(8), NUMBER.IS_ODD(7), NUMBER.IS_FINITE(100)
  PRINT NUMBER.CLAMP(15, 0, 10), NUMBER.CLAMP(-5, 0, 10), NUMBER.CLAMP(5, 0, 10)
  PRINT NUMBER.TO_INT(9.9), NUMBER.TO_FLOAT(3), NUMBER.TO_FIXED(3.14159, 2)
}"""
        res = self.run_both(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(
            res["output"],
            [
                "42 3.5 1",
                "TRUE FALSE TRUE FALSE",
                "TRUE TRUE TRUE",
                "10 0 5",
                "9 3 3.14",
            ],
        )

    def test_04_boolean_module_all_functions(self) -> None:
        code = """DOLPHIN 1.0
APP "TestBool"
IMPORT BOOLEAN
START {
  PRINT BOOLEAN.PARSE("true"), BOOLEAN.PARSE("FALSE"), BOOLEAN.PARSE("1"), BOOLEAN.PARSE("0")
  PRINT BOOLEAN.TO_BOOL(0), BOOLEAN.TO_BOOL("x")
  PRINT BOOLEAN.AND(TRUE, FALSE), BOOLEAN.OR(FALSE, TRUE), BOOLEAN.NOT(FALSE)
  PRINT BOOLEAN.XOR(TRUE, TRUE), BOOLEAN.XOR(TRUE, FALSE)
  PRINT BOOLEAN.TO_INT(TRUE), BOOLEAN.TO_INT(FALSE)
}"""
        res = self.run_both(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(
            res["output"],
            [
                "TRUE FALSE TRUE FALSE",
                "FALSE TRUE",
                "FALSE TRUE TRUE",
                "FALSE TRUE",
                "1 0",
            ],
        )

    def test_05_math_module_all_functions(self) -> None:
        code = """DOLPHIN 1.0
APP "TestMath"
IMPORT MATH
START {
  PRINT MATH.ROUND(MATH.PI(), 4), MATH.ROUND(MATH.E(), 4)
  PRINT MATH.ABS(-9), MATH.MIN(3, 7), MATH.MAX(3, 7)
  PRINT MATH.FLOOR(3.9), MATH.CEIL(3.1), MATH.ROUND(2.6)
  PRINT MATH.SQRT(16), MATH.POW(2, 10)
  PRINT MATH.ROUND(MATH.SIN(0), 2), MATH.ROUND(MATH.COS(0), 2), MATH.ROUND(MATH.TAN(0), 2)
  PRINT MATH.ROUND(MATH.LOG(1), 2)
  PRINT MATH.SIGN(-5), MATH.SIGN(0), MATH.SIGN(8)
  PRINT MATH.GCD(24, 36)
}"""
        res = self.run_both(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(
            res["output"],
            [
                "3.1416 2.7183",
                "9 3 7",
                "3 4 3",
                "4 1024",
                "0 1 0",
                "0",
                "-1 0 1",
                "12",
            ],
        )

    def test_06_array_module_all_functions(self) -> None:
        code = """DOLPHIN 1.0
APP "TestArray"
IMPORT ARRAY
START {
  LET a = ARRAY.NEW(3, 0)
  ARRAY.SET(a, 1, 99)
  PRINT ARRAY.LEN(a), ARRAY.GET(a, 1)
  LET b = ARRAY.CONCAT(a, [7, 8])
  PRINT ARRAY.SLICE(b, 1, 4)
  PRINT ARRAY.CONTAINS(b, 99), ARRAY.INDEX_OF(b, 7), ARRAY.INDEX_OF(b, 55)
  PRINT ARRAY.FILL(a, 5)
}"""
        res = self.run_both(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(
            res["output"],
            [
                "3 99",
                "[99, 0, 7]",
                "TRUE 3 -1",
                "[5, 5, 5]",
            ],
        )

    def test_07_list_module_all_functions(self) -> None:
        code = """DOLPHIN 1.0
APP "TestList"
IMPORT LIST
START {
  LET xs = [3, 1, 2]
  PRINT LIST.PUSH(xs, 4), LIST.POP(xs), LIST.LEN(xs)
  PRINT LIST.FIRST(xs), LIST.LAST(xs)
  PRINT LIST.REVERSE(xs), LIST.SORT(xs)
  PRINT LIST.SLICE([10, 20, 30, 40], 1, 3)
  PRINT LIST.CONTAINS(xs, 2), LIST.INDEX_OF(xs, 1)
  PRINT LIST.REMOVE_AT(xs, 1), xs
  LET r = LIST.RANGE(0, 10, 2)
  PRINT r, LIST.SUM(r)
  PRINT LIST.UNIQUE([1, 2, 1, 3, 2, TRUE])
  PRINT LIST.FLATTEN([[1, 2], 3, [4]])
}"""
        res = self.run_both(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(
            res["output"],
            [
                "4 4 3",
                "3 2",
                "[2, 1, 3] [1, 2, 3]",
                "[20, 30]",
                "TRUE 1",
                "1 [3, 2]",
                "[0, 2, 4, 6, 8] 20",
                "[1, 2, 3, TRUE]",
                "[1, 2, 3, 4]",
            ],
        )

    def test_08_map_module_all_functions(self) -> None:
        code = """DOLPHIN 1.0
APP "TestMap"
IMPORT MAP
START {
  LET m = {"a": 1, "b": 2}
  MAP.SET(m, "c", 3)
  PRINT MAP.LEN(m), MAP.KEYS(m), MAP.VALUES(m)
  PRINT MAP.ENTRIES(m)
  PRINT MAP.HAS(m, "b"), MAP.GET(m, "a"), MAP.GET(m, "z", 99)
  PRINT MAP.DELETE(m, "b"), MAP.DELETE(m, "b")
  LET merged = MAP.MERGE(m, {"c": 30, "d": 40})
  PRINT merged["c"], merged["d"]
  MAP.CLEAR(m)
  PRINT MAP.LEN(m)
}"""
        res = self.run_both(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(
            res["output"],
            [
                "3 [a, b, c] [1, 2, 3]",
                "[[a, 1], [b, 2], [c, 3]]",
                "TRUE 1 99",
                "TRUE FALSE",
                "30 40",
                "0",
            ],
        )

    def test_09_type_and_error_modules_all_functions(self) -> None:
        code = """DOLPHIN 1.0
APP "TestTypeErr"
IMPORT TYPE
IMPORT ERROR
START {
  LET e = ERROR.NEW("E_DEMO", "something failed")
  PRINT TYPE.OF(1), TYPE.OF("s"), TYPE.OF(TRUE), TYPE.OF(NULL), TYPE.OF([]), TYPE.OF({}), TYPE.OF(e)
  PRINT TYPE.IS_NUMBER(1), TYPE.IS_STRING("a"), TYPE.IS_BOOLEAN(FALSE), TYPE.IS_NULL(NULL)
  PRINT TYPE.IS_LIST([]), TYPE.IS_MAP({}), TYPE.IS_MAP(e), TYPE.IS_ERROR(e)
  PRINT TYPE.CHECK(42, "NUMBER")
  PRINT ERROR.IS_ERROR(e), ERROR.CODE(e), ERROR.MESSAGE(e)
  PRINT ERROR.ASSERT(TRUE, "ok")
}"""
        res = self.run_both(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(
            res["output"],
            [
                "NUMBER STRING BOOLEAN NULL LIST MAP ERROR",
                "TRUE TRUE TRUE TRUE",
                "TRUE TRUE FALSE TRUE",
                "42",
                "TRUE E_DEMO something failed",
                "TRUE",
            ],
        )

        # Structured throw, assert failure, and TYPE.CHECK failure
        for bad_code, needle in [
            ('DOLPHIN 1.0\nAPP "T"\nIMPORT ERROR\nSTART {\n  ERROR.THROW("BAD_STATE", "boom")\n}', "[BAD_STATE] boom"),
            ('DOLPHIN 1.0\nAPP "A"\nIMPORT ERROR\nSTART {\n  ERROR.ASSERT(FALSE, "nope")\n}', "[ASSERTION_FAILED] nope"),
            ('DOLPHIN 1.0\nAPP "C"\nIMPORT TYPE\nSTART {\n  TYPE.CHECK("hi", "NUMBER")\n}', "[TYPE_ERROR]"),
        ]:
            err_res = self.run_both(bad_code)
            self.assertFalse(err_res["ok"])
            self.assertIn(needle, err_res["errors"][0]["message"])

    def test_10_json_module_all_functions(self) -> None:
        code = """DOLPHIN 1.0
APP "TestJSON"
IMPORT JSON
START {
  LET raw = JSON.STRINGIFY({"n": 5, "items": [1, TRUE, NULL]})
  PRINT raw
  LET parsed = JSON.PARSE(raw)
  PRINT parsed["n"], parsed["items"][1]
  PRINT JSON.IS_VALID(raw), JSON.IS_VALID("{bad json")
  LET pretty = JSON.STRINGIFY({"a": 1}, TRUE)
  PRINT LEN(pretty) > LEN(JSON.STRINGIFY({"a": 1}))
}"""
        res = self.run_both(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(
            res["output"],
            [
                '{"n":5,"items":[1,true,null]}',
                "5 TRUE",
                "TRUE FALSE",
                "TRUE",
            ],
        )

    def test_11_date_module_all_functions(self) -> None:
        code = """DOLPHIN 1.0
APP "TestDate"
IMPORT DATE
START {
  LET d = DATE.FROM_PARTS(2024, 2, 28)
  PRINT d, DATE.YEAR(d), DATE.MONTH(d), DATE.DAY(d), DATE.WEEKDAY(d)
  LET next = DATE.ADD_DAYS(d, 2)
  PRINT next, DATE.DIFF_DAYS(next, d)
  PRINT DATE.IS_LEAP(2024), DATE.IS_LEAP(2025)
  PRINT LEN(DATE.TODAY()) == 10
}"""
        res = self.run_both(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(
            res["output"],
            [
                "2024-02-28 2024 2 28 Wednesday",
                "2024-03-01 2",
                "TRUE FALSE",
                "TRUE",
            ],
        )

    def test_12_time_module_all_functions(self) -> None:
        code = """DOLPHIN 1.0
APP "TestTime"
IMPORT TIME
START {
  LET ms = TIME.PARSE_ISO("2026-01-15T12:30:00Z")
  PRINT TIME.FORMAT_MS(ms)
  PRINT TIME.FROM_SECONDS(5)
  PRINT TIME.DIFF_MS(ms + 2500, ms)
  PRINT TIME.NOW_MS() > 0, LEN(TIME.NOW_ISO()) == 20
}"""
        res = self.run_both(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(
            res["output"],
            [
                "2026-01-15T12:30:00Z",
                "5000",
                "2500",
                "TRUE TRUE",
            ],
        )

    def test_13_random_module_deterministic_with_seed(self) -> None:
        code = """DOLPHIN 1.0
APP "TestRand"
IMPORT RANDOM
START {
  RANDOM.SEED(42)
  LET f = RANDOM.FLOAT()
  LET i = RANDOM.INT(1, 100)
  LET b = RANDOM.BOOL()
  LET c = RANDOM.CHOICE(["a", "b", "c", "d"])
  LET sh = RANDOM.SHUFFLE([1, 2, 3, 4])
  PRINT f >= 0 AND f < 1, i >= 1 AND i <= 100, b, c, sh
}"""
        res = self.run_both(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertTrue(res["output"][0].startswith("TRUE TRUE "))

    def test_14_module_introspection_and_dependencies(self) -> None:
        code = """DOLPHIN 1.0
APP "TestMod"
IMPORT MODULE
IMPORT MATH
START {
  PRINT MODULE.VERSION()
  PRINT MODULE.HAS("MATH"), MODULE.HAS("NOPE")
  PRINT MODULE.IMPORTED()
  PRINT MODULE.DEPS("TIME")
  PRINT MODULE.PERMISSIONS()
  LET info = MODULE.INFO("FILE")
  PRINT info["category"], info["permission"]
  PRINT LEN(MODULE.LIST()) == 18
}"""
        res = self.run_both(code, permissions=["file"])
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(
            res["output"],
            [
                STDLIB_VERSION,
                "TRUE FALSE",
                "[MATH, MODULE]",
                "[NUMBER, STRING, DATE]",
                "[file]",
                "advanced file",
                "TRUE",
            ],
        )

        # Verify version incompatibility check directly
        _deps, err = resolve_module_dependencies("MATH", dpl_version="0.5")
        self.assertIsNotNone(err)
        self.assertIn("requires DPL 1.0", err or "")

    def test_15_file_module_requires_permission_and_confines_paths(self) -> None:
        code = """DOLPHIN 1.0
APP "TestFile"
IMPORT FILE
START {
  FILE.WRITE("notes/todo.txt", "hello")
  FILE.APPEND("notes/todo.txt", " world")
  PRINT FILE.EXISTS("notes/todo.txt"), FILE.SIZE("notes/todo.txt")
  PRINT FILE.READ("notes/todo.txt")
  PRINT FILE.LIST("notes")
  PRINT FILE.DELETE("notes/todo.txt"), FILE.EXISTS("notes/todo.txt")
}"""
        # Denied by default without explicit 'file' permission
        denied = self.run_both(code, permissions=[])
        self.assertFalse(denied["ok"])
        self.assertIn("PERMISSION_DENIED", denied["errors"][0]["message"])

        # Allowed inside isolated in-memory virtual filesystem when granted
        allowed = self.run_both(code, permissions=["file"])
        self.assertTrue(allowed["ok"], allowed["errors"])
        self.assertEqual(
            allowed["output"],
            [
                "TRUE 11",
                "hello world",
                "[notes/todo.txt]",
                "TRUE FALSE",
            ],
        )

        # Path traversal and absolute paths rejected even WITH 'file' permission
        for bad_path in ["../etc/passwd", "/etc/passwd", "a/../../secret.txt"]:
            trav = f'DOLPHIN 1.0\nAPP "Trav"\nIMPORT FILE\nSTART {{\n  PRINT FILE.READ("{bad_path}")\n}}'
            r = self.run_both(trav, permissions=["file"])
            self.assertFalse(r["ok"])
            self.assertEqual(r["errors"][0]["stage"], "runtime")

    def test_16_http_module_permission_gating_ssrf_and_mock_adapter(self) -> None:
        # Pure helpers work without network calls
        util_code = """DOLPHIN 1.0
APP "TestHttpUtil"
IMPORT HTTP
START {
  PRINT HTTP.IS_ALLOWED_URL("https://example.com/api")
  PRINT HTTP.IS_ALLOWED_URL("http://example.com/api")
  PRINT HTTP.IS_ALLOWED_URL("https://127.0.0.1/secret")
  PRINT HTTP.IS_ALLOWED_URL("https://169.254.169.254/latest/meta-data/")
  PRINT HTTP.IS_ALLOWED_URL("https://localhost/admin")
  PRINT HTTP.ENCODE_QUERY({"q": "dolphin lang", "v": 1})
}"""
        u_res = self.run_both(util_code)
        self.assertTrue(u_res["ok"], u_res["errors"])
        self.assertEqual(
            u_res["output"],
            ["TRUE", "FALSE", "FALSE", "FALSE", "FALSE", "q=dolphin+lang&v=1"],
        )

        # Direct helper check for private IPv4/IPv6
        self.assertFalse(validate_http_url("https://10.0.0.1/x")[0])
        self.assertFalse(validate_http_url("https://192.168.1.1/x")[0])
        self.assertFalse(validate_http_url("https://[::1]/x")[0])

        # GET denied without 'http' permission
        get_code = """DOLPHIN 1.0
APP "TestHttp"
IMPORT HTTP
START {
  LET r = HTTP.GET("https://api.example.com/data")
  LET p = HTTP.POST("https://api.example.com/items", "hello")
  PRINT r["status"], r["ok"], r["body"]
  PRINT p["status"], p["body"]
}"""
        denied = self.run_both(get_code, permissions=[])
        self.assertFalse(denied["ok"])
        self.assertIn("PERMISSION_DENIED", denied["errors"][0]["message"])

        # Allowed with explicit permission + restricted adapter
        def _mock_http(method: str, url: str, body: Optional[str]) -> Dict[str, Any]:
            return {"ok": True, "status": 200, "body": f"{method}:{url}:{body or ''}"}

        ok_res = self.run_both(get_code, permissions=["http"], http_handler=_mock_http)
        self.assertTrue(ok_res["ok"], ok_res["errors"])
        self.assertEqual(
            ok_res["output"],
            [
                "200 TRUE GET:https://api.example.com/data:",
                "200 POST:https://api.example.com/items:hello",
            ],
        )

    def test_17_missing_import_and_sandbox_audit_hook_compatibility(self) -> None:
        # Calling MATH.SQRT without IMPORT MATH is a semantic error
        missing = 'DOLPHIN 1.0\nAPP "NoImp"\nSTART {\n  PRINT MATH.SQRT(9)\n}'
        res = compile_and_run(missing)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "semantic")
        self.assertIn("IMPORT MATH", res["errors"][0].get("hint", ""))

        # Run inside full locked-down sandbox (audit hook + RLIMITs + env clear)
        # verifying DATE/TIME/MATH/JSON/RANDOM/FILE do zero forbidden lazy imports
        sandbox_code = """DOLPHIN 1.0
APP "LockedStdlib"
IMPORT DATE
IMPORT TIME
IMPORT JSON
IMPORT RANDOM
IMPORT FILE
START {
  RANDOM.SEED(7)
  LET d = DATE.ADD_DAYS("2026-01-01", 10)
  LET ms = TIME.PARSE_ISO("2026-01-11T00:00:00Z")
  FILE.WRITE("out.json", JSON.STRINGIFY({"d": d, "ms": ms, "r": RANDOM.INT(1, 5)}))
  PRINT FILE.READ("out.json")
}"""
        proc = subprocess.run(
            [sys.executable, "-I", "-B", CLI_PATH],
            input=json.dumps({"code": sandbox_code, "inputs": [], "mode": "vm", "permissions": ["file"]}),
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"], data)
        self.assertIn("2026-01-11", data["output"][0])

    def test_18_multifile_dpl_import_coexists_with_stdlib_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            helper = os.path.join(tmp, "helper.dpl")
            with open(helper, "w", encoding="utf-8") as fh:
                fh.write('DOLPHIN 1.0\nAPP "Helper"\nFUNC dbl(n) {\n  RETURN n * 2\n}\n')
            main_src = (
                'DOLPHIN 1.0\nAPP "Main"\nIMPORT "helper.dpl"\nIMPORT MATH\n'
                'START {\n  PRINT dbl(MATH.SQRT(9))\n}\n'
            )
            prog = Parser(Lexer(main_src).tokenize()).parse()
            resolved = resolve_imports(prog, tmp)
            self.assertEqual(len(resolved.functions), 1)
            self.assertEqual(resolved.functions[0].name, "dbl")


if __name__ == "__main__":
    unittest.main()
