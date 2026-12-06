"""Cross-engine parity, security, and artifact tests for DPL Phase 5 Web Compiler."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from typing import Any, Dict, List, Optional

from dpl.cli import compile_and_run
from dpl.extensions import WebBackend
from dpl.ir import IRGenerator
from dpl.lexer import Lexer
from dpl.parser import Parser
from dpl.semantic import SemanticAnalyzer
from dpl.web_backend import ES2022WebBackend, compile_to_web_project

NODE_BIN = shutil.which("node")
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CLI_PATH = os.path.join(REPO_ROOT, "dpl", "cli.py")


def _run_web_bundle_in_node(
    files: List[Dict[str, Any]],
    inputs: Optional[List[str]] = None,
    limits: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    """Write compiled web bundle into an isolated temp dir and run `program.js` in Node.

    Used strictly inside the unit test suite for AST/VM/Web output parity checks.
    The production Express server never executes generated JavaScript.
    """
    assert NODE_BIN is not None, "node binary is required to run ES2022 parity tests"
    with tempfile.TemporaryDirectory(prefix="dpl_web_test_") as tmpdir:
        for f in files:
            target = os.path.join(tmpdir, f["path"])
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8") as fh:
                fh.write(f["content"])

        opts: Dict[str, Any] = {"inputs": list(inputs or [])}
        if limits:
            opts.update(limits)

        runner_js = (
            "import { runProgram, DPLRuntimeError } from './src/program.js';\n"
            f"const opts = {json.dumps(opts)};\n"
            "try {\n"
            "  const res = await runProgram(opts);\n"
            "  const polluted = ({}).polluted === true;\n"
            "  process.stdout.write(JSON.stringify({ ok: true, res, polluted }));\n"
            "} catch (err) {\n"
            "  if (err instanceof DPLRuntimeError) {\n"
            "    process.stdout.write(JSON.stringify({ ok: false, error: err.toJSON() }));\n"
            "  } else {\n"
            "    process.stdout.write(JSON.stringify({ ok: false, error: { message: String(err) } }));\n"
            "  }\n"
            "}\n"
        )
        runner_path = os.path.join(tmpdir, "_test_runner.mjs")
        with open(runner_path, "w", encoding="utf-8") as fh:
            fh.write(runner_js)

        proc = subprocess.run(
            [NODE_BIN, runner_path],
            cwd=tmpdir,
            capture_output=True,
            text=True,
            timeout=10,
            env={"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")},
        )
        if proc.returncode != 0:
            raise AssertionError(
                f"Node exited with {proc.returncode}.\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
            )
        return json.loads(proc.stdout)


@unittest.skipIf(NODE_BIN is None, "Node.js not available in test environment")
class TestDPLWebBackend(unittest.TestCase):
    def _assert_three_way_parity(
        self,
        code: str,
        inputs: Optional[List[str]] = None,
        check_variables: bool = True,
        source_filename: str = "test.dpl",
    ) -> Dict[str, Any]:
        ast_res = compile_and_run(code, inputs=inputs or [], include_artifacts=False, mode="ast")
        vm_res = compile_and_run(code, inputs=inputs or [], include_artifacts=False, mode="vm")
        self.assertTrue(ast_res["ok"], f"AST failed: {ast_res['errors']}")
        self.assertTrue(vm_res["ok"], f"VM failed: {vm_res['errors']}")

        web_build = compile_to_web_project(code, source_filename=source_filename)
        self.assertTrue(web_build["ok"], f"Web compile failed: {web_build['errors']}")

        web_run = _run_web_bundle_in_node(web_build["files"], inputs=inputs)
        self.assertTrue(web_run["ok"], f"Web runtime failed: {web_run.get('error')}")
        self.assertFalse(web_run.get("polluted"), "Object.prototype was polluted!")

        web_res = web_run["res"]
        self.assertEqual(web_res["output"], ast_res["output"], "Web output differs from AST output")
        self.assertEqual(web_res["output"], vm_res["output"], "Web output differs from VM output")

        if check_variables:
            self.assertEqual(web_res["variables"], ast_res["variables"], "Web variables differ from AST")
            self.assertEqual(web_res["variables"], vm_res["variables"], "Web variables differ from VM")
        return web_build

    def test_01_implements_web_backend_contract(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "Contract"\nSTART {\n  PRINT "ok"\n}'
        tokens = Lexer(code).tokenize()
        program = Parser(tokens).parse()
        self.assertTrue(SemanticAnalyzer().analyze(program)["valid"])
        ir = IRGenerator().generate(program)

        backend = ES2022WebBackend(source_filename="Contract.dpl", source_code=code)
        self.assertIsInstance(backend, WebBackend)
        self.assertEqual(backend.target_name, "web-es2022")
        self.assertEqual(backend.status, "implemented")

        artifacts = backend.emit("Contract", ir)
        paths = {a.path for a in artifacts}
        expected = {
            "index.html",
            "package.json",
            "vite.config.js",
            "README.md",
            "src/styles.css",
            "src/runtime.js",
            "src/program.js",
            "src/program.js.map",
            "src/main.js",
        }
        self.assertEqual(paths, expected)

    def test_02_example_first_program_parity(self) -> None:
        code = """DOLPHIN 1.0

APP "FirstProgram"

START {
  LET name = "Dolphin"
  LET version = 1
  PRINT name
  PRINT version
}"""
        self._assert_three_way_parity(code, source_filename="FirstProgram.dpl")

    def test_03_example_arithmetic_and_logic_parity(self) -> None:
        code = """DOLPHIN 1.0

APP "ArithmeticAndLogic"

START {
  LET price = 24.5
  LET quantity = 3
  LET subtotal = price * quantity
  LET tax = ROUND(subtotal * 0.08, 2)
  LET total = subtotal + tax
  LET qualified = total >= 50 AND NOT FALSE

  PRINT "Subtotal:", subtotal
  PRINT "Tax (8%):", tax
  PRINT "Total:", total
  PRINT "Free shipping:", qualified
  PRINT "Type of total:", TYPE(total)
}"""
        self._assert_three_way_parity(code, source_filename="ArithmeticAndLogic.dpl")

    def test_04_example_fizzbuzz_parity(self) -> None:
        code = """DOLPHIN 1.0

APP "FizzBuzzLoop"

START {
  REPEAT n FROM 1 TO 15 {
    IF n % 15 == 0 {
      PRINT "FizzBuzz"
    } ELSE IF n % 3 == 0 {
      PRINT "Fizz"
    } ELSE IF n % 5 == 0 {
      PRINT "Buzz"
    } ELSE {
      PRINT n
    }
  }
}"""
        self._assert_three_way_parity(code, source_filename="FizzBuzzLoop.dpl")

    def test_05_example_fibonacci_recursion_parity(self) -> None:
        code = """DOLPHIN 1.0

APP "Fibonacci"

FUNC fib(n) {
  IF n <= 1 {
    RETURN n
  }
  RETURN fib(n - 1) + fib(n - 2)
}

FUNC banner(title) {
  PRINT "=== " + title + " ==="
}

START {
  banner("First 10 Fibonacci Numbers")
  REPEAT i FROM 0 TO 9 {
    PRINT "fib(" + TO_STR(i) + ") =", fib(i)
  }
}"""
        self._assert_three_way_parity(code, source_filename="Fibonacci.dpl")

    def test_06_example_interactive_input_parity(self) -> None:
        code = """DOLPHIN 1.0

APP "InteractiveGreeting"

START {
  INPUT name "What is your name?"
  LET ageText = INPUT("How old are you?")
  LET age = TO_NUM(ageText)

  PRINT "Welcome, " + name + "!"
  IF age >= 18 {
    PRINT "Status: Adult account (" + TO_STR(LEN(name)) + " char username)"
  } ELSE {
    PRINT "Status: Student account"
  }
}"""
        self._assert_three_way_parity(
            code, inputs=["Elena", "28"], source_filename="InteractiveGreeting.dpl"
        )

    def test_07_control_flow_break_continue_range_restore(self) -> None:
        code = """DOLPHIN 1.0
APP "ControlFlow"
START {
  LET i = 99
  LET sum = 0
  REPEAT i FROM 1 TO 10 {
    IF i == 3 {
      CONTINUE
    }
    IF i == 8 {
      BREAK
    }
    sum = sum + i
  }
  PRINT "after range i =", i
  PRINT "sum =", sum

  LET ticks = 0
  REPEAT 4 {
    ticks = ticks + 1
  }
  PRINT "ticks =", ticks

  LET w = 5
  WHILE w > 0 {
    w = w - 2
  }
  PRINT "w =", w
}"""
        self._assert_three_way_parity(code)

    def test_08_nested_functions_and_closures(self) -> None:
        code = """DOLPHIN 1.0
APP "Closures"
START {
  LET base = 10
  FUNC addBase(x) {
    FUNC doubleIt(y) {
      RETURN y * 2
    }
    RETURN doubleIt(x) + base
  }
  PRINT addBase(5)
  base = 100
  PRINT addBase(5)
}"""
        self._assert_three_way_parity(code)

    def test_09_collections_and_all_21_builtins_parity(self) -> None:
        code = """DOLPHIN 1.0
APP "Builtins"
START {
  LET arr = [10, 20]
  LET newLen = PUSH(arr, 30)
  LET popped = POP(arr)
  arr[0] = 15
  PRINT newLen, popped, arr[0], LEN(arr)

  LET m = {"a": 1, "b": 2}
  m["c"] = 3
  PRINT KEYS(m), HAS(m, "b"), HAS(m, "z"), m["c"], m["missing"]

  LET s = "Dolphin42"
  PRINT CHAR_AT(s, 0), CHAR_AT(s, 99), SUBSTR(s, 0, 7), STR_FIND(s, "phi")
  LET parts = SPLIT("x,y,z", ",")
  PRINT JOIN(parts, "-")
  PRINT IS_ALPHA("abc"), IS_DIGIT("123"), IS_ALNUM("a1"), IS_DIGIT("1a")
  PRINT ORD("A"), CHR(66)
  PRINT JSON_STR([1, TRUE, NULL, "hi"])
  PRINT TO_NUM("42"), TO_NUM(TRUE), TO_STR(FALSE), TYPE(NULL), TYPE(arr), TYPE(m)
  PRINT ABS(-7.5), ROUND(2.5), ROUND(3.5), ROUND(3.14159, 2)
  PRINT (-7) % 4, 7 % 4, 10 / 2, 5 / 2
}"""
        self._assert_three_way_parity(code)

    def test_10_supported_stdlib_modules_parity(self) -> None:
        code = """DOLPHIN 1.0
APP "StdlibWeb"
IMPORT STRING
IMPORT NUMBER
IMPORT BOOLEAN
IMPORT MATH

START {
  PRINT STRING.UPPER("dolphin"), STRING.LOWER("WEB"), STRING.TRIM("  hi  ")
  PRINT STRING.CONTAINS("hello world", "world"), STRING.STARTS_WITH("abc", "a"), STRING.ENDS_WITH("abc", "c")
  PRINT STRING.REPLACE("a-b-a", "a", "x"), STRING.JOIN(["k", "v"], "=")
  PRINT STRING.SUBSTR("abcdef", 1, 4), STRING.LEN("test"), STRING.REPEAT("ab", 3)
  PRINT STRING.REVERSE("abc"), STRING.INDEX_OF("banana", "na")

  PRINT NUMBER.PARSE("19"), NUMBER.IS_INT(4), NUMBER.IS_FLOAT(4.5)
  PRINT NUMBER.IS_EVEN(8), NUMBER.IS_ODD(7), NUMBER.IS_FINITE(10)
  PRINT NUMBER.CLAMP(15, 0, 10), NUMBER.TO_INT(-3.9), NUMBER.TO_FIXED(3.14159, 2)

  PRINT BOOLEAN.PARSE("true"), BOOLEAN.PARSE("0"), BOOLEAN.TO_BOOL("")
  PRINT BOOLEAN.AND(TRUE, FALSE), BOOLEAN.OR(FALSE, TRUE), BOOLEAN.NOT(FALSE)
  PRINT BOOLEAN.XOR(TRUE, TRUE), BOOLEAN.XOR(TRUE, FALSE), BOOLEAN.TO_INT(TRUE)

  PRINT MATH.ABS(-9), MATH.MIN(3, 8), MATH.MAX(3, 8)
  PRINT MATH.FLOOR(3.7), MATH.CEIL(3.2), MATH.ROUND(2.5), MATH.ROUND(3.456, 2)
  PRINT MATH.SQRT(25), MATH.POW(2, 10), MATH.SIGN(-4), MATH.SIGN(0), MATH.GCD(48, 18)
}"""
        self._assert_three_way_parity(code)

    def test_11_structured_runtime_errors_with_line_numbers(self) -> None:
        cases = [
            ('DOLPHIN 1.0\nAPP "Div0"\nSTART {\n  LET x = 10 / 0\n  PRINT x\n}', "DIVISION_BY_ZERO", 4),
            ('DOLPHIN 1.0\nAPP "Mod0"\nSTART {\n  LET x = 10 % 0\n  PRINT x\n}', "MODULO_BY_ZERO", 4),
            ('DOLPHIN 1.0\nAPP "OOB"\nSTART {\n  LET a = [1, 2]\n  PRINT a[5]\n}', "INDEX_ERROR", 5),
            ('DOLPHIN 1.0\nAPP "NoIn"\nSTART {\n  INPUT x "Enter:"\n}', "MISSING_INPUT", 4),
            (
                'DOLPHIN 1.0\nAPP "Inf"\nSTART {\n  WHILE TRUE {\n    LET x = 1\n  }\n}',
                "LOOP_LIMIT",
                4,
            ),
            (
                'DOLPHIN 1.0\nAPP "Rec"\nFUNC f(n) {\n  RETURN f(n + 1)\n}\nSTART {\n  PRINT f(1)\n}',
                "STACK_OVERFLOW",
                4,
            ),
        ]
        for code, expected_code, expected_line in cases:
            with self.subTest(expected_code=expected_code):
                build = compile_to_web_project(code)
                self.assertTrue(build["ok"], f"Build failed: {build['errors']}")
                run = _run_web_bundle_in_node(
                    build["files"], limits={"maxLoopIterations": 50, "maxCallDepth": 16}
                )
                self.assertFalse(run["ok"])
                err = run["error"]
                self.assertEqual(err["stage"], "runtime")
                self.assertEqual(err["code"], expected_code)
                self.assertEqual(err["line"], expected_line)

    def test_12_unsupported_and_privileged_modules_rejected_honestly(self) -> None:
        for mod, call in [
            ("AI", 'AI.GENERATE("hi")'),
            ("FILE", 'FILE.EXISTS("a.txt")'),
            ("HTTP", 'HTTP.GET("https://example.com")'),
            ("DATE", "DATE.TODAY()"),
        ]:
            with self.subTest(mod=mod):
                code = f'DOLPHIN 1.0\nAPP "Unsupported"\nIMPORT {mod}\nSTART {{\n  PRINT {call}\n}}'
                build = compile_to_web_project(code)
                self.assertFalse(build["ok"])
                self.assertEqual(build["files"], [])
                self.assertTrue(any(mod in e["message"] for e in build["errors"]))

    def test_13_security_escaping_csp_and_prototype_pollution(self) -> None:
        evil_app = '</script><img src=x onerror="alert(1)">'
        evil_app_escaped = evil_app.replace('"', '\\"')
        code = f"""DOLPHIN 1.0
APP "{evil_app_escaped}"
START {{
  LET payload = "</script><script>alert(1)</script>"
  LET m = {{"__proto__": {{"polluted": TRUE}}, "constructor": "safe", "toString": "ok"}}
  PRINT payload
  PRINT m["constructor"], m["toString"]
}}"""
        build = compile_to_web_project(code, source_filename="../../evil<>.dpl")
        self.assertTrue(build["ok"], f"Build failed: {build['errors']}")
        file_map = {f["path"]: f["content"] for f in build["files"]}

        # Filename sanitized against traversal
        self.assertNotIn("..", build["sourceFile"])
        self.assertNotIn("/", build["sourceFile"])

        # HTML escaped and strict CSP present
        index_html = file_map["index.html"]
        self.assertIn("Content-Security-Policy", index_html)
        self.assertIn("script-src 'self'", index_html)
        self.assertIn("connect-src 'none'", index_html)
        self.assertNotIn("<img src=x", index_html)
        self.assertNotIn("</script><img", index_html)

        # No unsafe sinks or raw script breakout in generated JS
        for js_path in ("src/program.js", "src/runtime.js", "src/main.js"):
            js = file_map[js_path]
            self.assertNotIn("</script>", js)
            self.assertNotIn("innerHTML", js)
            self.assertNotIn("outerHTML", js)
            self.assertNotIn("document.write", js)
            self.assertNotIn("new Function", js)
            self.assertNotIn("eval(", js)

        # Execute in Node and confirm no prototype pollution and exact output
        run = _run_web_bundle_in_node(build["files"])
        self.assertTrue(run["ok"])
        self.assertFalse(run["polluted"])
        self.assertEqual(run["res"]["output"][0], "</script><script>alert(1)</script>")
        self.assertEqual(run["res"]["output"][1], "safe ok")

    def test_14_source_map_v3_and_toggle(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "MapTest"\nSTART {\n  LET a = 1\n  PRINT a\n}'
        with_map = compile_to_web_project(code, source_filename="MapTest.dpl", include_source_map=True)
        self.assertTrue(with_map["ok"])
        fmap = {f["path"]: f["content"] for f in with_map["files"]}
        self.assertIn("src/program.js.map", fmap)
        self.assertIn("//# sourceMappingURL=program.js.map", fmap["src/program.js"])

        sm = json.loads(fmap["src/program.js.map"])
        self.assertEqual(sm["version"], 3)
        self.assertEqual(sm["file"], "program.js")
        self.assertEqual(sm["sources"], ["MapTest.dpl"])
        self.assertEqual(sm["sourcesContent"], [code])
        self.assertGreater(len(sm["mappings"]), 0)

        no_map = compile_to_web_project(code, include_source_map=False)
        self.assertTrue(no_map["ok"])
        fmap_no = {f["path"]: f["content"] for f in no_map["files"]}
        self.assertNotIn("src/program.js.map", fmap_no)
        self.assertNotIn("sourceMappingURL", fmap_no["src/program.js"])

    def test_15_isolated_cli_compile_web_under_sandbox(self) -> None:
        payload = json.dumps(
            {
                "code": 'DOLPHIN 1.0\nAPP "CliWeb"\nSTART {\n  PRINT 2 + 3\n}',
                "sourceFileName": "CliWeb.dpl",
                "includeSourceMap": True,
            }
        )
        proc = subprocess.run(
            [sys.executable, "-I", "-B", CLI_PATH, "--compile-web"],
            input=payload,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["target"], "web-es2022")
        self.assertEqual(len(data["files"]), 9)


if __name__ == "__main__":
    unittest.main()
