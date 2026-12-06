"""Comprehensive automated unit tests for Dolphin Language (DPL) Core v0.1.

Covers every supported syntax feature, compiler stage artifact (tokens, AST,
semantics, IR), built-in functions, and invalid-code error reporting with line numbers.
"""

import unittest

from dpl.cli import compile_and_run


class TestDPLCoreV01(unittest.TestCase):
    # --- Core Syntax & Data Types ---

    def test_prompt_canonical_first_program_curly_quotes(self) -> None:
        code = (
            "DOLPHIN 1.0\n\n"
            "APP \u201cFirstProgram\u201d\n\n"
            "START {\n"
            "  LET name = \u201cDolphin\u201d\n"
            "  LET version = 1\n"
            "  PRINT name\n"
            "  PRINT version\n"
            "}\n"
        )
        res = compile_and_run(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["appName"], "FirstProgram")
        self.assertEqual(res["version"], "1.0")
        self.assertEqual(res["output"], ["Dolphin", "1"])

    def test_variables_and_reassignment(self) -> None:
        code = """
DOLPHIN 1.0
APP "Vars"
START {
  LET count = 10
  SET count = count + 5
  count = count * 2
  PRINT count
}
"""
        res = compile_and_run(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["output"], ["30"])

    def test_strings_escapes_and_concatenation(self) -> None:
        code = r'''
DOLPHIN 1.0
APP "Strings"
START {
  LET greeting = "Hello"
  LET target = "World"
  PRINT greeting + ", " + target + "!"
  PRINT "Line1\tTabbed"
  PRINT "Score:", 100
}
'''
        res = compile_and_run(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["output"], ["Hello, World!", "Line1\tTabbed", "Score: 100"])

    def test_numbers_and_arithmetic_precedence(self) -> None:
        code = """
DOLPHIN 1.0
APP "Math"
START {
  LET a = 2 + 3 * 4
  LET b = (2 + 3) * 4
  LET c = 15 / 3
  LET d = 7 / 2
  LET e = 17 % 5
  LET f = -a + 4
  PRINT a, b, c, d, e, f
}
"""
        res = compile_and_run(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["output"], ["14 20 5 3.5 2 -10"])

    def test_booleans_and_logic_operators(self) -> None:
        code = """
DOLPHIN 1.0
APP "Booleans"
START {
  LET active = TRUE
  LET archived = FALSE
  PRINT active AND NOT archived
  PRINT archived OR (10 > 5)
  PRINT 4 == 4
  PRINT 4 != 5
  PRINT 3 <= 3 AND 5 >= 6
}
"""
        res = compile_and_run(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["output"], ["TRUE", "TRUE", "TRUE", "TRUE", "FALSE"])

    def test_comments_ignored(self) -> None:
        code = """
// Leading comment
DOLPHIN 1.0
# Hash style comment
APP "Comments"
START {
  LET x = 42 // inline comment
  # another comment
  PRINT x
}
"""
        res = compile_and_run(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["output"], ["42"])

    # --- Control Flow ---

    def test_if_else_if_else(self) -> None:
        code = """
DOLPHIN 1.0
APP "Conditionals"
FUNC classify(score) {
  IF score >= 90 {
    RETURN "A"
  } ELSE IF score >= 75 {
    RETURN "B"
  } ELSE {
    RETURN "C"
  }
}
START {
  PRINT classify(95)
  PRINT classify(80)
  PRINT classify(60)
}
"""
        res = compile_and_run(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["output"], ["A", "B", "C"])

    def test_repeat_count_loop(self) -> None:
        code = """
DOLPHIN 1.0
APP "RepeatCount"
START {
  LET total = 0
  REPEAT 4 TIMES {
    total = total + 3
  }
  PRINT total
  REPEAT 2 {
    PRINT "ping"
  }
}
"""
        res = compile_and_run(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["output"], ["12", "ping", "ping"])

    def test_repeat_range_loop(self) -> None:
        code = """
DOLPHIN 1.0
APP "RepeatRange"
START {
  LET sum = 0
  REPEAT i FROM 1 TO 5 {
    sum = sum + i
  }
  PRINT sum
}
"""
        res = compile_and_run(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["output"], ["15"])

    # --- Functions & Recursion ---

    def test_functions_and_recursion(self) -> None:
        code = """
DOLPHIN 1.0
APP "Recursion"
FUNC factorial(n) {
  IF n <= 1 {
    RETURN 1
  }
  RETURN n * factorial(n - 1)
}
START {
  PRINT factorial(6)
}
"""
        res = compile_and_run(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["output"], ["720"])

    # --- INPUT & Built-ins ---

    def test_input_statement_and_expression(self) -> None:
        code = """
DOLPHIN 1.0
APP "Interactive"
START {
  INPUT user "Name:"
  LET ageStr = INPUT("Age:")
  LET nextAge = TO_NUM(ageStr) + 1
  PRINT "Hi " + user + ", next year you turn " + TO_STR(nextAge)
}
"""
        res = compile_and_run(code, inputs=["Maya", "24"])
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["output"], ["Name:", "Age:", "Hi Maya, next year you turn 25"])

    def test_builtin_functions(self) -> None:
        code = """
DOLPHIN 1.0
APP "Builtins"
START {
  PRINT LEN("Dolphin")
  PRINT TYPE(123)
  PRINT TYPE(TRUE)
  PRINT ABS(-9)
  PRINT ROUND(3.14159, 2)
}
"""
        res = compile_and_run(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["output"], ["7", "NUMBER", "BOOLEAN", "9", "3.14"])

    # --- Compiler Pipeline Artifacts ---

    def test_pipeline_produces_tokens_ast_symbols_and_ir(self) -> None:
        code = """
DOLPHIN 1.0
APP "Artifacts"
START {
  LET x = 2 + 3
  PRINT x
}
"""
        res = compile_and_run(code, include_artifacts=True)
        self.assertTrue(res["ok"], res["errors"])
        self.assertGreater(len(res["artifacts"]["tokens"]), 8)
        self.assertEqual(res["artifacts"]["ast"]["node"], "Program")
        self.assertEqual(res["artifacts"]["symbols"][0]["name"], "x")
        ir_ops = [ins["op"] for ins in res["artifacts"]["ir"]]
        self.assertIn("HEADER", ir_ops)
        self.assertIn("ADD", ir_ops)
        self.assertIn("PRINT", ir_ops)
        self.assertIn("HALT", ir_ops)

    # --- Invalid Code & Error Reporting with Line Numbers ---

    def test_lexer_unterminated_string_error(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "Bad"\nSTART {\n  LET s = "unterminated\n}\n'
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "lexer")
        self.assertEqual(res["errors"][0]["line"], 4)

    def test_parser_missing_header_error(self) -> None:
        code = 'APP "NoHeader"\nSTART {\n  PRINT 1\n}\n'
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "parser")
        self.assertEqual(res["errors"][0]["line"], 1)

    def test_parser_missing_start_block_error(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "NoStart"\n'
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "parser")

    def test_semantic_undeclared_variable_error(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "Undef"\nSTART {\n  PRINT missingVar\n}\n'
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "semantic")
        self.assertEqual(res["errors"][0]["line"], 4)
        self.assertIn("missingVar", res["errors"][0]["message"])

    def test_semantic_function_arity_mismatch(self) -> None:
        code = """
DOLPHIN 1.0
APP "Arity"
FUNC pair(a, b) {
  RETURN a + b
}
START {
  PRINT pair(1)
}
"""
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "semantic")
        self.assertEqual(res["errors"][0]["line"], 8)

    def test_semantic_return_outside_function(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "BadReturn"\nSTART {\n  RETURN 1\n}\n'
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "semantic")
        self.assertEqual(res["errors"][0]["line"], 4)

    def test_runtime_division_by_zero(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "DivZero"\nSTART {\n  LET x = 10 / 0\n  PRINT x\n}\n'
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "runtime")
        self.assertEqual(res["errors"][0]["line"], 4)

    def test_runtime_missing_input_error(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "NoInput"\nSTART {\n  INPUT name\n  PRINT name\n}\n'
        res = compile_and_run(code, inputs=[])
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "runtime")
        self.assertEqual(res["errors"][0]["line"], 4)

    def test_sandbox_recursion_depth_guard(self) -> None:
        code = """
DOLPHIN 1.0
APP "InfiniteRec"
FUNC boom(n) {
  RETURN boom(n + 1)
}
START {
  PRINT boom(0)
}
"""
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "runtime")
        self.assertIn("stack depth", res["errors"][0]["message"])

    def test_sandbox_loop_limit_guard(self) -> None:
        code = """
DOLPHIN 1.0
APP "HugeLoop"
START {
  REPEAT 999999 TIMES {
    PRINT "x"
  }
}
"""
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "runtime")
        self.assertIn("limit", res["errors"][0]["message"])


if __name__ == "__main__":
    unittest.main()
