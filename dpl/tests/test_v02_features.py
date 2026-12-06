"""Automated unit tests for Phase 9 language additions: collections, WHILE, BREAK/CONTINUE, built-ins, and IMPORT modules."""

import os
import tempfile
import unittest

from dpl.cli import compile_and_run
from dpl.errors import SemanticError
from dpl.interpreter import Interpreter
from dpl.lexer import Lexer
from dpl.modules import resolve_imports
from dpl.parser import Parser
from dpl.semantic import SemanticAnalyzer


class TestDPLCollectionsAndModules(unittest.TestCase):
    def test_while_break_and_continue(self) -> None:
        code = """
DOLPHIN 1.0
APP "WhileTest"
START {
  LET i = 0
  LET sum = 0
  WHILE i < 10 {
    i = i + 1
    IF i % 2 == 0 {
      CONTINUE
    }
    IF i > 7 {
      BREAK
    }
    sum = sum + i
  }
  PRINT sum
}
"""
        res = compile_and_run(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["output"], ["16"])  # 1 + 3 + 5 + 7

    def test_break_outside_loop_is_semantic_error(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "BadBreak"\nSTART {\n  BREAK\n}\n'
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "semantic")
        self.assertEqual(res["errors"][0]["line"], 4)

    def test_list_literal_indexing_and_mutation(self) -> None:
        code = """
DOLPHIN 1.0
APP "Lists"
START {
  LET items = [10, 20, 30]
  PUSH(items, 40)
  items[1] = 25
  LET last = POP(items)
  PRINT LEN(items), items[0], items[1], last, TYPE(items)
}
"""
        res = compile_and_run(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["output"], ["3 10 25 40 LIST"])

    def test_map_literal_has_keys_and_mutation(self) -> None:
        code = """
DOLPHIN 1.0
APP "Maps"
START {
  LET user = {"name": "Ada", "role": "engineer"}
  user["level"] = 3
  PRINT user["name"], HAS(user, "role"), HAS(user, "missing"), LEN(KEYS(user)), TYPE(user)
}
"""
        res = compile_and_run(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["output"], ["Ada TRUE FALSE 3 MAP"])

    def test_string_and_json_builtins(self) -> None:
        code = """
DOLPHIN 1.0
APP "StrBuiltins"
START {
  LET s = "Dolphin"
  PRINT CHAR_AT(s, 0), SUBSTR(s, 1, 4), STR_FIND(s, "ph")
  PRINT IS_ALPHA("A"), IS_DIGIT("7"), IS_ALNUM("_")
  PRINT ORD("A"), CHR(66)
  PRINT JOIN(SPLIT("a,b,c", ","), "-")
  PRINT JSON_STR({"ok": TRUE, "n": 2})
}
"""
        res = compile_and_run(code)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(
            res["output"],
            [
                "D olp 3",
                "TRUE TRUE FALSE",
                "65 B",
                "a-b-c",
                '{"ok":true,"n":2}',
            ],
        )

    def test_module_import_merges_functions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "math_mod.dpl"), "w", encoding="utf-8") as fh:
                fh.write('DOLPHIN 1.0\nAPP "MathMod"\nFUNC square(x) {\n  RETURN x * x\n}\n')
            main_src = 'DOLPHIN 1.0\nAPP "Main"\nIMPORT "math_mod.dpl"\nSTART {\n  PRINT square(9)\n}\n'
            prog = Parser(Lexer(main_src).tokenize()).parse()
            resolved = resolve_imports(prog, tmp)
            sem = SemanticAnalyzer().analyze(resolved)
            self.assertTrue(sem["valid"], sem["errors"])
            out = Interpreter().run(resolved)["output"]
            self.assertEqual(out, ["81"])

    def test_module_import_blocks_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = 'DOLPHIN 1.0\nAPP "Escape"\nIMPORT "../outside.dpl"\nSTART {\n  PRINT 1\n}\n'
            prog = Parser(Lexer(src).tokenize()).parse()
            with self.assertRaises(SemanticError):
                resolve_imports(prog, tmp)

    def test_module_import_detects_cycles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "a.dpl"), "w", encoding="utf-8") as fh:
                fh.write('DOLPHIN 1.0\nAPP "A"\nIMPORT "b.dpl"\n')
            with open(os.path.join(tmp, "b.dpl"), "w", encoding="utf-8") as fh:
                fh.write('DOLPHIN 1.0\nAPP "B"\nIMPORT "a.dpl"\n')
            src = 'DOLPHIN 1.0\nAPP "Main"\nIMPORT "a.dpl"\nSTART {\n  PRINT 1\n}\n'
            prog = Parser(Lexer(src).tokenize()).parse()
            with self.assertRaises(SemanticError):
                resolve_imports(prog, tmp)


if __name__ == "__main__":
    unittest.main()
