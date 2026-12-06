"""Comprehensive test suite for DPL Phase 2 Native Virtual Machine & IR Verifier.

Includes:
- Dual-engine AST vs VM equivalence across every example program in src/data/examples.ts
- Typed IR representation & 35-opcode coverage checks
- IR verifier negative tests (malformed opcodes, arity, targets, labels, functions, HALT)
- Full VM runtime coverage: arithmetic, comparisons, logic, variables, jumps,
  REPEAT/RANGE/WHILE loops, BREAK/CONTINUE, functions, recursion, closures,
  collections, all 21 built-ins, INPUT/OUTPUT, line-numbered runtime errors,
  and resource/security limits (steps, loops, call depth, output, string len, memory).
"""

import os
import re
import unittest
from typing import Any, Dict, List, Optional, Tuple

from dpl.cli import compile_and_run
from dpl.errors import DPLRuntimeError, IRVerificationError
from dpl.ir import IRGenerator, IRInstruction
from dpl.lexer import Lexer
from dpl.parser import Parser
from dpl.semantic import SemanticAnalyzer
from dpl.vm import (
    DPLVirtualMachine,
    IROpcode,
    IRVerifier,
    OperandKind,
    verify_and_run_ir,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EXAMPLES_TS_PATH = os.path.join(REPO_ROOT, "src", "data", "examples.ts")


def _load_ide_examples() -> List[Tuple[str, str, List[str]]]:
    """Extract (name, code, defaultInputs) for every example in src/data/examples.ts."""
    with open(EXAMPLES_TS_PATH, "r", encoding="utf-8") as fh:
        raw = fh.read()
    start = raw.index("export const EXAMPLE_PROGRAMS")
    end = raw.index("export const BUILTIN_DOCS")
    section = raw[start:end]

    pattern = re.compile(
        r'name:\s*"([^"]+)".*?(?:defaultInputs:\s*"([^"]*)".*?)?code:\s*`([^`]*)`',
        re.DOTALL,
    )
    examples: List[Tuple[str, str, List[str]]] = []
    for m in pattern.finditer(section):
        name = m.group(1)
        default_in = m.group(2)
        code = m.group(3)
        inputs = default_in.replace("\\n", "\n").splitlines() if default_in else []
        examples.append((name, code, inputs))
    return examples


def _compile_to_ir(code: str) -> List[IRInstruction]:
    tokens = Lexer(code).tokenize()
    program = Parser(tokens).parse()
    sem = SemanticAnalyzer().analyze(program)
    assert sem["valid"], f"Unexpected semantic errors: {sem['errors']}"
    return IRGenerator().generate(program)


class TestDPLVirtualMachine(unittest.TestCase):
    """38 VM-specific and AST-vs-VM equivalence tests."""

    def assert_engines_agree(
        self,
        code: str,
        inputs: Optional[List[str]] = None,
        check_variables: bool = True,
        check_error_message: bool = True,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        ast_res = compile_and_run(code, inputs=inputs or [], include_artifacts=False, mode="ast")
        vm_res = compile_and_run(code, inputs=inputs or [], include_artifacts=False, mode="vm")

        self.assertEqual(ast_res["mode"], "ast")
        self.assertEqual(vm_res["mode"], "vm")
        self.assertEqual(ast_res["ok"], vm_res["ok"], f"ok mismatch:\nAST={ast_res}\nVM={vm_res}")
        self.assertEqual(ast_res["output"], vm_res["output"], f"output mismatch:\nAST={ast_res['output']}\nVM={vm_res['output']}")
        self.assertEqual(ast_res["appName"], vm_res["appName"])
        self.assertEqual(ast_res["version"], vm_res["version"])

        if ast_res["ok"]:
            if check_variables:
                self.assertEqual(
                    ast_res["variables"],
                    vm_res["variables"],
                    f"variables mismatch:\nAST={ast_res['variables']}\nVM={vm_res['variables']}",
                )
        else:
            self.assertEqual(len(ast_res["errors"]), len(vm_res["errors"]))
            for a_err, v_err in zip(ast_res["errors"], vm_res["errors"]):
                self.assertEqual(a_err["stage"], v_err["stage"])
                self.assertEqual(a_err["line"], v_err["line"])
                if check_error_message:
                    self.assertEqual(a_err["message"], v_err["message"])

        return ast_res, vm_res

    # ------------------------------------------------------------------
    # 1. Default mode & CLI mode selector contract
    # ------------------------------------------------------------------

    def test_01_default_execution_mode_remains_ast(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "DefaultCheck"\nSTART {\n  PRINT "ok"\n}'
        res = compile_and_run(code)
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "ast")
        self.assertEqual(res["engine"], "python-dpl-0.1.0")

    def test_02_vm_mode_reports_vm_engine(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "VMCheck"\nSTART {\n  PRINT "ok"\n}'
        res = compile_and_run(code, mode="vm")
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "vm")
        self.assertEqual(res["engine"], "python-dpl-vm-0.2.0")
        self.assertEqual(res["output"], ["ok"])

    def test_03_invalid_execution_mode_rejected(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "BadMode"\nSTART {\n  PRINT "x"\n}'
        res = compile_and_run(code, mode="jit")
        self.assertFalse(res["ok"])
        self.assertIn("Invalid execution mode", res["errors"][0]["message"])

    # ------------------------------------------------------------------
    # 2. All IDE example programs executed through BOTH AST & VM
    # ------------------------------------------------------------------

    def test_04_all_ide_examples_equivalent_ast_and_vm(self) -> None:
        examples = _load_ide_examples()
        self.assertGreaterEqual(len(examples), 6, "Expected all 6 IDE example programs")
        for name, code, default_inputs in examples:
            with self.subTest(example=name):
                self.assert_engines_agree(code, inputs=default_inputs)

    # ------------------------------------------------------------------
    # 3. Typed instruction representation & IR verifier
    # ------------------------------------------------------------------

    def test_05_typed_instruction_representation_and_enum_count(self) -> None:
        self.assertEqual(len(list(IROpcode)), 35)
        code = 'DOLPHIN 1.0\nAPP "Typed"\nSTART {\n  LET x = 42\n  PRINT x\n}'
        ir = _compile_to_ir(code)
        verified = IRVerifier().verify(ir)
        self.assertEqual(verified.app_name, "Typed")
        self.assertEqual(verified.version, "1.0")
        self.assertIn("L_START", verified.labels)
        load_const = next(i for i in verified.instructions if i.op == IROpcode.LOAD_CONST)
        self.assertEqual(load_const.target.kind, OperandKind.TEMP)  # type: ignore[union-attr]
        self.assertEqual(load_const.args[0].kind, OperandKind.CONST)
        self.assertEqual(load_const.args[0].value, 42)
        as_dict = load_const.to_dict()
        self.assertEqual(as_dict["op"], "LOAD_CONST")

    def test_06_verifier_rejects_empty_stream(self) -> None:
        with self.assertRaises(IRVerificationError) as ctx:
            IRVerifier().verify([])
        self.assertIn("empty", ctx.exception.message.lower())

    def test_07_verifier_rejects_unknown_opcode(self) -> None:
        bad = [
            IRInstruction(0, "LABEL", ["L_START"], None, line=3),
            IRInstruction(1, "EXEC_SHELL", ["ls"], None, line=4),
            IRInstruction(2, "HALT", [], None, line=5),
        ]
        with self.assertRaises(IRVerificationError) as ctx:
            IRVerifier().verify(bad)
        self.assertEqual(ctx.exception.line, 4)
        self.assertIn("unknown opcode", ctx.exception.message.lower())

    def test_08_verifier_rejects_bad_arity(self) -> None:
        bad = [
            IRInstruction(0, "LABEL", ["L_START"], None, line=1),
            IRInstruction(1, "ADD", ["t0"], "t1", line=7),
            IRInstruction(2, "HALT", [], None, line=8),
        ]
        with self.assertRaises(IRVerificationError) as ctx:
            IRVerifier().verify(bad)
        self.assertEqual(ctx.exception.line, 7)

    def test_09_verifier_rejects_missing_or_unexpected_target(self) -> None:
        missing_target = [
            IRInstruction(0, "LABEL", ["L_START"], None, line=1),
            IRInstruction(1, "LOAD_CONST", [10], None, line=2),
            IRInstruction(2, "HALT", [], None, line=3),
        ]
        with self.assertRaises(IRVerificationError):
            IRVerifier().verify(missing_target)

        unexpected_target = [
            IRInstruction(0, "LABEL", ["L_START"], None, line=1),
            IRInstruction(1, "PRINT", [], "t0", line=2),
            IRInstruction(2, "HALT", [], None, line=3),
        ]
        with self.assertRaises(IRVerificationError):
            IRVerifier().verify(unexpected_target)

    def test_10_verifier_rejects_duplicate_and_undefined_labels(self) -> None:
        dup = [
            IRInstruction(0, "LABEL", ["L_START"], None, line=1),
            IRInstruction(1, "LABEL", ["L_START"], None, line=2),
            IRInstruction(2, "HALT", [], None, line=3),
        ]
        with self.assertRaises(IRVerificationError) as ctx:
            IRVerifier().verify(dup)
        self.assertIn("duplicate label", ctx.exception.message.lower())

        undef = [
            IRInstruction(0, "LABEL", ["L_START"], None, line=1),
            IRInstruction(1, "JMP", ["L_NOWHERE"], None, line=6),
            IRInstruction(2, "HALT", [], None, line=7),
        ]
        with self.assertRaises(IRVerificationError) as ctx2:
            IRVerifier().verify(undef)
        self.assertEqual(ctx2.exception.line, 6)
        self.assertIn("undefined label", ctx2.exception.message.lower())

    def test_11_verifier_rejects_mismatched_function_blocks(self) -> None:
        unclosed = [
            IRInstruction(0, "FUNC_BEGIN", ["foo", "a"], None, line=2),
            IRInstruction(1, "RET", ["NULL"], None, line=3),
            IRInstruction(2, "LABEL", ["L_START"], None, line=5),
            IRInstruction(3, "HALT", [], None, line=6),
        ]
        with self.assertRaises(IRVerificationError):
            IRVerifier().verify(unclosed)

        stray_end = [
            IRInstruction(0, "FUNC_END", ["foo"], None, line=2),
            IRInstruction(1, "LABEL", ["L_START"], None, line=3),
            IRInstruction(2, "HALT", [], None, line=4),
        ]
        with self.assertRaises(IRVerificationError):
            IRVerifier().verify(stray_end)

        dup_param = [
            IRInstruction(0, "FUNC_BEGIN", ["foo", "x", "x"], None, line=2),
            IRInstruction(1, "FUNC_END", ["foo"], None, line=3),
            IRInstruction(2, "LABEL", ["L_START"], None, line=4),
            IRInstruction(3, "HALT", [], None, line=5),
        ]
        with self.assertRaises(IRVerificationError):
            IRVerifier().verify(dup_param)

    def test_12_verifier_rejects_missing_start_halt_and_odd_map(self) -> None:
        no_start = [IRInstruction(0, "HALT", [], None, line=1)]
        with self.assertRaises(IRVerificationError):
            IRVerifier().verify(no_start)

        no_halt = [IRInstruction(0, "LABEL", ["L_START"], None, line=1)]
        with self.assertRaises(IRVerificationError):
            IRVerifier().verify(no_halt)

        odd_map = [
            IRInstruction(0, "LABEL", ["L_START"], None, line=1),
            IRInstruction(1, "LOAD_CONST", ["k"], "t0", line=2),
            IRInstruction(2, "MAP_NEW", ["t0"], "t1", line=2),
            IRInstruction(3, "HALT", [], None, line=3),
        ]
        with self.assertRaises(IRVerificationError):
            IRVerifier().verify(odd_map)

    def test_13_verifier_rejects_invalid_target_kind_for_store(self) -> None:
        bad = [
            IRInstruction(0, "LABEL", ["L_START"], None, line=1),
            IRInstruction(1, "LOAD_CONST", [1], "t0", line=2),
            IRInstruction(2, "DECL_STORE", ["t0"], "t1", line=2),  # must be $var
            IRInstruction(3, "HALT", [], None, line=3),
        ]
        with self.assertRaises(IRVerificationError):
            IRVerifier().verify(bad)

    # ------------------------------------------------------------------
    # 4. Arithmetic, unary, comparisons, logic
    # ------------------------------------------------------------------

    def test_14_arithmetic_precedence_and_division_promotion(self) -> None:
        code = """DOLPHIN 1.0
APP "Arith"
START {
  LET a = 2 + 3 * 4 - 1
  LET b = (2 + 3) * (4 - 1)
  LET c = 10 / 2
  LET d = 7 / 2
  LET e = 17 % 5
  LET f = -a + -(-4)
  PRINT a, b, c, d, e, f
  PRINT TYPE(c), TYPE(d)
}"""
        _, vm = self.assert_engines_agree(code)
        self.assertEqual(vm["output"], ["13 15 5 3.5 2 -9", "NUMBER NUMBER"])

    def test_15_string_concatenation_with_mixed_types(self) -> None:
        code = """DOLPHIN 1.0
APP "Concat"
START {
  LET s = "v" + 2 + " ready=" + TRUE + " null=" + NULL
  PRINT s
}"""
        _, vm = self.assert_engines_agree(code)
        self.assertEqual(vm["output"], ["v2 ready=TRUE null=NULL"])

    def test_16_comparisons_numbers_strings_booleans_and_mixed(self) -> None:
        code = """DOLPHIN 1.0
APP "Cmp"
START {
  PRINT 5 == 5.0, 5 != 6, 1 == TRUE, 0 == FALSE, NULL == NULL
  PRINT 3 < 4, 4 <= 4, 5 > 2, 5 >= 6
  PRINT "apple" < "banana", "zoo" >= "ant", "a" == "a"
}"""
        _, vm = self.assert_engines_agree(code)
        self.assertEqual(
            vm["output"],
            [
                "TRUE TRUE FALSE FALSE TRUE",
                "TRUE TRUE TRUE FALSE",
                "TRUE TRUE TRUE",
            ],
        )

    def test_17_logical_operators_and_truthiness(self) -> None:
        code = """DOLPHIN 1.0
APP "Logic"
START {
  PRINT TRUE AND FALSE, TRUE OR FALSE, NOT FALSE, NOT TRUE
  PRINT NOT 0, NOT "", NOT [], NOT {}, NOT NULL
  PRINT NOT 1, NOT "hi", NOT [1], NOT {"a": 1}
}"""
        _, vm = self.assert_engines_agree(code)
        self.assertEqual(
            vm["output"],
            [
                "FALSE TRUE TRUE FALSE",
                "TRUE TRUE TRUE TRUE TRUE",
                "FALSE FALSE FALSE FALSE",
            ],
        )

    # ------------------------------------------------------------------
    # 5. Variables, reassignment, conditionals, I/O
    # ------------------------------------------------------------------

    def test_18_variables_and_reassignment(self) -> None:
        code = """DOLPHIN 1.0
APP "Vars"
START {
  LET x = 10
  LET y = x * 2
  x = y + 5
  LET flag = FALSE
  flag = TRUE
  PRINT x, y, flag
}"""
        _, vm = self.assert_engines_agree(code)
        self.assertEqual(vm["output"], ["25 20 TRUE"])
        self.assertEqual(
            vm["variables"],
            [
                {"name": "x", "type": "NUMBER", "value": "25"},
                {"name": "y", "type": "NUMBER", "value": "20"},
                {"name": "flag", "type": "BOOLEAN", "value": "TRUE"},
            ],
        )

    def test_19_conditional_branches_if_else_if_else(self) -> None:
        code = """DOLPHIN 1.0
APP "Branches"
FUNC classify(n) {
  IF n < 0 {
    RETURN "neg"
  } ELSE IF n == 0 {
    RETURN "zero"
  } ELSE IF n < 10 {
    RETURN "small"
  } ELSE {
    RETURN "big"
  }
}
START {
  PRINT classify(-5), classify(0), classify(7), classify(42)
}"""
        _, vm = self.assert_engines_agree(code)
        self.assertEqual(vm["output"], ["neg zero small big"])

    def test_20_input_statement_and_expression_with_prompts(self) -> None:
        code = """DOLPHIN 1.0
APP "IO"
START {
  INPUT user "Name:"
  LET city = INPUT("City:")
  INPUT raw
  PRINT user + "@" + city + "#" + raw
}"""
        _, vm = self.assert_engines_agree(code, inputs=["Ada", "London", "99"])
        self.assertEqual(vm["output"], ["Name:", "City:", "Ada@London#99"])

    def test_21_missing_input_produces_runtime_error_with_line(self) -> None:
        code = """DOLPHIN 1.0
APP "MissingIn"
START {
  LET a = 1
  INPUT missing "Need input:"
  PRINT missing
}"""
        _, vm = self.assert_engines_agree(code, inputs=[])
        self.assertFalse(vm["ok"])
        self.assertEqual(vm["errors"][0]["line"], 5)

    # ------------------------------------------------------------------
    # 6. Loops & loop control (REPEAT, RANGE, WHILE, BREAK, CONTINUE)
    # ------------------------------------------------------------------

    def test_22_repeat_count_and_zero_count(self) -> None:
        code = """DOLPHIN 1.0
APP "RepCount"
START {
  LET sum = 0
  REPEAT 5 {
    sum = sum + 3
  }
  REPEAT 0 {
    sum = sum + 100
  }
  PRINT sum
}"""
        _, vm = self.assert_engines_agree(code)
        self.assertEqual(vm["output"], ["15"])

    def test_23_repeat_range_and_outer_variable_preservation(self) -> None:
        code = """DOLPHIN 1.0
APP "RepRange"
START {
  LET i = 999
  LET acc = 0
  REPEAT i FROM 1 TO 5 {
    acc = acc + i
  }
  REPEAT k FROM 5 TO 1 {
    acc = acc + 1000
  }
  PRINT acc, i
}"""
        _, vm = self.assert_engines_agree(code)
        self.assertEqual(vm["output"], ["15 999"])

    def test_24_while_break_and_continue(self) -> None:
        code = """DOLPHIN 1.0
APP "WhileCtrl"
START {
  LET n = 0
  LET out = []
  WHILE n < 10 {
    n = n + 1
    IF n % 2 == 0 {
      CONTINUE
    }
    IF n > 7 {
      BREAK
    }
    PUSH(out, n)
  }
  PRINT JOIN(out, ",")
}"""
        _, vm = self.assert_engines_agree(code)
        self.assertEqual(vm["output"], ["1,3,5,7"])

    def test_25_continue_and_break_inside_repeat_count_and_range(self) -> None:
        code = """DOLPHIN 1.0
APP "RepeatCtrl"
START {
  LET seen = 0
  LET kept = 0
  REPEAT 6 {
    seen = seen + 1
    IF seen == 2 OR seen == 4 {
      CONTINUE
    }
    IF seen == 6 {
      BREAK
    }
    kept = kept + 1
  }
  LET odds = []
  REPEAT j FROM 1 TO 8 {
    IF j % 2 == 0 {
      CONTINUE
    }
    IF j == 7 {
      BREAK
    }
    PUSH(odds, j)
  }
  PRINT seen, kept, JOIN(odds, "-")
}"""
        _, vm = self.assert_engines_agree(code)
        self.assertEqual(vm["output"], ["6 3 1-3-5"])

    def test_26_nested_loops_reset_inner_iteration_counter(self) -> None:
        code = """DOLPHIN 1.0
APP "NestedLoops"
START {
  LET total = 0
  REPEAT r FROM 1 TO 4 {
    REPEAT c FROM 1 TO 4 {
      total = total + r * c
    }
  }
  PRINT total
}"""
        _, vm = self.assert_engines_agree(code)
        self.assertEqual(vm["output"], ["100"])

    # ------------------------------------------------------------------
    # 7. Functions, recursion, mutual recursion, closures
    # ------------------------------------------------------------------

    def test_27_functions_implicit_null_and_early_return(self) -> None:
        code = """DOLPHIN 1.0
APP "Funcs"
FUNC noop(x) {
  LET y = x + 1
}
FUNC firstPositive(a, b) {
  IF a > 0 {
    RETURN a
  }
  IF b > 0 {
    RETURN b
  }
  RETURN 0
}
START {
  LET r = noop(5)
  PRINT r, TYPE(r)
  PRINT firstPositive(-2, 9), firstPositive(4, 9), firstPositive(-1, -3)
}"""
        _, vm = self.assert_engines_agree(code)
        self.assertEqual(vm["output"], ["NULL NULL", "9 4 0"])

    def test_28_recursion_factorial_and_fibonacci(self) -> None:
        code = """DOLPHIN 1.0
APP "Rec"
FUNC fact(n) {
  IF n <= 1 {
    RETURN 1
  }
  RETURN n * fact(n - 1)
}
FUNC fib(n) {
  IF n <= 1 {
    RETURN n
  }
  RETURN fib(n - 1) + fib(n - 2)
}
START {
  PRINT fact(6), fib(10)
}"""
        _, vm = self.assert_engines_agree(code)
        self.assertEqual(vm["output"], ["720 55"])

    def test_29_mutual_recursion_even_odd(self) -> None:
        code = """DOLPHIN 1.0
APP "Mutual"
FUNC isEven(n) {
  IF n == 0 {
    RETURN TRUE
  }
  RETURN isOdd(n - 1)
}
FUNC isOdd(n) {
  IF n == 0 {
    RETURN FALSE
  }
  RETURN isEven(n - 1)
}
START {
  PRINT isEven(8), isEven(7), isOdd(9), isOdd(4)
}"""
        _, vm = self.assert_engines_agree(code)
        self.assertEqual(vm["output"], ["TRUE FALSE TRUE FALSE"])

    def test_30_nested_function_closure_reads_and_mutates_outer_var(self) -> None:
        code = """DOLPHIN 1.0
APP "Closure"
START {
  LET counter = 10
  FUNC bump(delta) {
    counter = counter + delta
    RETURN counter
  }
  PRINT bump(5), bump(3), counter
}"""
        _, vm = self.assert_engines_agree(code)
        self.assertEqual(vm["output"], ["15 18 18"])

    # ------------------------------------------------------------------
    # 8. Collections & all 21 built-in functions
    # ------------------------------------------------------------------

    def test_31_lists_maps_indexing_and_mutation(self) -> None:
        code = """DOLPHIN 1.0
APP "Collections"
START {
  LET nums = [10, 20, 30]
  nums[1] = 25
  PUSH(nums, 40)
  LET popped = POP(nums)
  LET m = {"a": 1, "b": 2}
  m["c"] = 3
  PRINT nums, popped, LEN(nums), m["a"], m["missing"]
  PRINT HAS(m, "b"), HAS(m, "z"), KEYS(m)
  LET s = "dolphin"
  PRINT s[0], s[6], s[99]
}"""
        _, vm = self.assert_engines_agree(code)
        self.assertEqual(
            vm["output"],
            [
                "[10, 25, 30] 40 3 1 NULL",
                "TRUE FALSE [a, b, c]",
                "d n ",
            ],
        )

    def test_32_all_string_numeric_and_json_builtins(self) -> None:
        code = """DOLPHIN 1.0
APP "Builtins"
START {
  PRINT CHAR_AT("abc", 1), CHAR_AT("abc", 9)
  PRINT SUBSTR("dolphin", 0, 4), STR_FIND("dolphin", "phi")
  LET parts = SPLIT("x,y,z", ",")
  PRINT JOIN(parts, "|")
  PRINT IS_ALPHA("abc"), IS_DIGIT("123"), IS_ALNUM("a1")
  PRINT ORD("A"), CHR(66)
  PRINT JSON_STR({"k": [1, TRUE, NULL]})
  PRINT TO_NUM("42"), TO_NUM("3.5"), TO_NUM(TRUE), TO_STR(99)
  PRINT ABS(-12), ROUND(3.14159, 2), ROUND(2.6)
}"""
        self.assert_engines_agree(code)

    # ------------------------------------------------------------------
    # 9. Runtime errors with exact source locations
    # ------------------------------------------------------------------

    def test_33_runtime_errors_div_mod_zero_and_line_numbers(self) -> None:
        div_code = """DOLPHIN 1.0
APP "DivZero"
START {
  LET x = 10
  LET y = 0
  PRINT x / y
}"""
        _, vm_div = self.assert_engines_agree(div_code)
        self.assertFalse(vm_div["ok"])
        self.assertEqual(vm_div["errors"][0]["line"], 6)

        mod_code = """DOLPHIN 1.0
APP "ModZero"
START {
  LET x = 10
  LET y = 0
  PRINT x % y
}"""
        _, vm_mod = self.assert_engines_agree(mod_code)
        self.assertFalse(vm_mod["ok"])
        self.assertEqual(vm_mod["errors"][0]["line"], 6)

    def test_34_runtime_errors_type_mismatch_and_bounds(self) -> None:
        cases = [
            'DOLPHIN 1.0\nAPP "T1"\nSTART {\n  PRINT "a" - 1\n}',
            'DOLPHIN 1.0\nAPP "T2"\nSTART {\n  PRINT TRUE + FALSE\n}',
            'DOLPHIN 1.0\nAPP "T3"\nSTART {\n  PRINT "a" < 5\n}',
            'DOLPHIN 1.0\nAPP "T4"\nSTART {\n  PRINT -"hi"\n}',
            'DOLPHIN 1.0\nAPP "T5"\nSTART {\n  LET a = [1, 2]\n  PRINT a[5]\n}',
            'DOLPHIN 1.0\nAPP "T6"\nSTART {\n  LET a = [1, 2]\n  a[-1] = 9\n}',
            'DOLPHIN 1.0\nAPP "T7"\nSTART {\n  LET a = []\n  PRINT POP(a)\n}',
            'DOLPHIN 1.0\nAPP "T8"\nSTART {\n  PRINT TO_NUM("nope")\n}',
        ]
        for idx, code in enumerate(cases):
            with self.subTest(case=idx):
                _, vm = self.assert_engines_agree(code)
                self.assertFalse(vm["ok"])
                self.assertEqual(vm["errors"][0]["stage"], "runtime")

    def test_35_repeat_bounds_validation_errors(self) -> None:
        cases = [
            'DOLPHIN 1.0\nAPP "R1"\nSTART {\n  REPEAT -3 {\n    PRINT 1\n  }\n}',
            'DOLPHIN 1.0\nAPP "R2"\nSTART {\n  REPEAT 2.5 {\n    PRINT 1\n  }\n}',
            'DOLPHIN 1.0\nAPP "R3"\nSTART {\n  REPEAT "abc" {\n    PRINT 1\n  }\n}',
            'DOLPHIN 1.0\nAPP "R4"\nSTART {\n  REPEAT i FROM "a" TO 5 {\n    PRINT i\n  }\n}',
        ]
        for idx, code in enumerate(cases):
            with self.subTest(case=idx):
                _, vm = self.assert_engines_agree(code)
                self.assertFalse(vm["ok"])
                self.assertEqual(vm["errors"][0]["line"], 4)

    # ------------------------------------------------------------------
    # 10. Sandbox execution, memory, recursion, and output limits
    # ------------------------------------------------------------------

    def test_36_vm_enforces_step_and_loop_limits(self) -> None:
        inf_code = 'DOLPHIN 1.0\nAPP "Inf"\nSTART {\n  WHILE TRUE {\n    LET x = 1\n  }\n}'
        res = compile_and_run(inf_code, mode="vm")
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "runtime")

        # Tight explicit step limit
        ir = _compile_to_ir('DOLPHIN 1.0\nAPP "Steps"\nSTART {\n  REPEAT 50 {\n    LET x = 1\n  }\n}')
        with self.assertRaises(DPLRuntimeError) as ctx:
            verify_and_run_ir(ir, max_steps=25)
        self.assertIn("step limit", ctx.exception.message.lower())

    def test_37_vm_enforces_recursion_depth_limit(self) -> None:
        rec_code = """DOLPHIN 1.0
APP "DeepRec"
FUNC dive(n) {
  RETURN dive(n + 1)
}
START {
  PRINT dive(1)
}"""
        _, vm = self.assert_engines_agree(rec_code)
        self.assertFalse(vm["ok"])
        self.assertIn("call stack depth", vm["errors"][0]["message"].lower())

    def test_38_vm_enforces_output_string_and_memory_limits(self) -> None:
        # Output line limit
        ir_lines = _compile_to_ir('DOLPHIN 1.0\nAPP "OutL"\nSTART {\n  REPEAT 20 {\n    PRINT "hi"\n  }\n}')
        with self.assertRaises(DPLRuntimeError) as ctx1:
            verify_and_run_ir(ir_lines, max_output_lines=5)
        self.assertIn("output line limit", ctx1.exception.message.lower())

        # Output char limit
        ir_chars = _compile_to_ir('DOLPHIN 1.0\nAPP "OutC"\nSTART {\n  REPEAT 10 {\n    PRINT "1234567890"\n  }\n}')
        with self.assertRaises(DPLRuntimeError) as ctx2:
            verify_and_run_ir(ir_chars, max_output_chars=25)
        self.assertIn("output size limit", ctx2.exception.message.lower())

        # String concat bomb
        bomb = """DOLPHIN 1.0
APP "Bomb"
START {
  LET s = "a"
  REPEAT 20 {
    s = s + s
  }
  PRINT LEN(s)
}"""
        _, vm_bomb = self.assert_engines_agree(bomb)
        self.assertFalse(vm_bomb["ok"])
        self.assertIn("maximum length", vm_bomb["errors"][0]["message"].lower())

        # Collection memory limit
        ir_mem = _compile_to_ir(
            'DOLPHIN 1.0\nAPP "Mem"\nSTART {\n  LET xs = []\n  REPEAT 50 {\n    PUSH(xs, 1)\n  }\n}'
        )
        with self.assertRaises(DPLRuntimeError) as ctx3:
            verify_and_run_ir(ir_mem, max_collection_items=10)
        self.assertIn("memory allocation limit", ctx3.exception.message.lower())

    def test_39_vm_rejects_uninitialized_temp_register(self) -> None:
        bad_runtime = [
            IRInstruction(0, "LABEL", ["L_START"], None, line=1),
            IRInstruction(1, "PRINT", ["t99"], None, line=2),
            IRInstruction(2, "HALT", [], None, line=3),
        ]
        verified = IRVerifier().verify(bad_runtime)
        with self.assertRaises(DPLRuntimeError) as ctx:
            DPLVirtualMachine().run(verified)
        self.assertEqual(ctx.exception.line, 2)
        self.assertIn("uninitialized", ctx.exception.message.lower())


if __name__ == "__main__":
    unittest.main()
