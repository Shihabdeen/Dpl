"""Reproducible Phase 9 Self-Hosting Bootstrap & Differential Equivalence Tests.

Verifies:
  1. Compiler A (Python reference) and Compiler B (DPL-written compiler) produce
     byte-for-byte identical normalized TAC IR across all canonical language features.
  2. Compiler A and Compiler B reject invalid programs at the same stage and line.
  3. Self-hosting bootstrap fixpoint: Compiler B compiles every one of its own
     6 .dpl source modules (ast, lexer, parser, semantic, ir, compiler) and matches
     Compiler A's IR SHA-256 hash deterministically across repeated runs.
"""

import os
import unittest

from dpl.bootstrap import (
    CORPUS_PROGRAMS,
    SELFHOST_DIR,
    SELFHOST_MODULES,
    DPLBootstrapVerifier,
    verify_normalized_ir,
)
from dpl.stdlib import StdlibRuntime
from dpl.vm import DPLVirtualMachine


class TestDPLSelfHostingBootstrap(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.verifier = DPLBootstrapVerifier()

    def test_bootstrap_stage_and_fixpoint_contract(self) -> None:
        self.assertEqual(self.verifier.bootstrap_stage(), 3)
        self.assertTrue(self.verifier.verify_fixpoint("abc", "abc"))
        self.assertFalse(self.verifier.verify_fixpoint("abc", "def"))

    def test_compiler_a_and_b_corpus_equivalence(self) -> None:
        for name, src, expect_ok in CORPUS_PROGRAMS:
            with self.subTest(program=name):
                res = self.verifier.compare_source(src, mode="program", include_ir=False)
                self.assertEqual(
                    res["compilerA"]["ok"],
                    expect_ok,
                    f"Compiler A unexpected ok state for {name}: {res['compilerA']}",
                )
                self.assertEqual(
                    res["compilerB"]["ok"],
                    expect_ok,
                    f"Compiler B unexpected ok state for {name}: {res['compilerB']}",
                )
                self.assertTrue(
                    res["equivalent"],
                    f"Compiler A vs B mismatch on {name}: {res['firstDiff']}",
                )

    def test_compiler_b_ir_verifies_and_executes_on_vm(self) -> None:
        src = (
            'DOLPHIN 1.0\n'
            'APP "VMExec"\n'
            'IMPORT MATH\n'
            'IMPORT STRING\n'
            'START {\n'
            '  LET root = MATH.SQRT(25)\n'
            '  LET label = STRING.UPPER("dpl")\n'
            '  PRINT label, root\n'
            '}\n'
        )
        res_a = self.verifier.compile_with_a(src, mode="program")
        res_b = self.verifier.compile_with_b(src, mode="program")
        self.assertTrue(res_a["ok"])
        self.assertTrue(res_b["ok"])
        self.assertEqual(res_a["irHash"], res_b["irHash"])

        verified = verify_normalized_ir(res_b["ir"])
        vm = DPLVirtualMachine(stdlib=StdlibRuntime(imported_modules={"MATH", "STRING"}))
        run_res = vm.run(verified)
        self.assertEqual(run_res["output"], ["DPL 5"])

    def test_compiler_b_runs_on_native_vm_engine(self) -> None:
        src = (
            'DOLPHIN 1.0\n'
            'APP "BootstrapOnVM"\n'
            'IMPORT MATH\n'
            'IMPORT DB\n'
            'FUNC square(x) {\n'
            '  RETURN x * x\n'
            '}\n'
            'START {\n'
            '  LET v = square(MATH.FLOOR(3.9))\n'
            '  PRINT v\n'
            '}\n'
        )
        res_a = self.verifier.compile_with_a(src, mode="program")
        res_b_ast = self.verifier.compile_with_b(src, mode="program", engine="ast")
        res_b_vm = self.verifier.compile_with_b(src, mode="program", engine="vm")
        self.assertTrue(res_a["ok"])
        self.assertTrue(res_b_ast["ok"])
        self.assertTrue(res_b_vm["ok"])
        self.assertEqual(res_a["irHash"], res_b_ast["irHash"])
        self.assertEqual(res_b_ast["irHash"], res_b_vm["irHash"])

    def test_selfhost_compiles_all_own_modules_deterministically(self) -> None:
        for mod_name in SELFHOST_MODULES:
            with self.subTest(module=mod_name):
                mod_path = os.path.join(SELFHOST_DIR, mod_name)
                with open(mod_path, "r", encoding="utf-8") as fh:
                    src = fh.read()

                stage0 = self.verifier.compile_with_a(src, mode="module")
                stage1 = self.verifier.compile_with_b(src, mode="module")
                stage2 = self.verifier.compile_with_b(src, mode="module")

                self.assertTrue(stage0["ok"], f"Stage 0 failed on {mod_name}: {stage0['errors']}")
                self.assertTrue(stage1["ok"], f"Stage 1 failed on {mod_name}: {stage1['errors']}")
                self.assertTrue(stage2["ok"], f"Stage 2 failed on {mod_name}: {stage2['errors']}")
                self.assertEqual(
                    stage0["irHash"],
                    stage1["irHash"],
                    f"Stage 0 (Python) != Stage 1 (DPL) IR for {mod_name}",
                )
                self.assertEqual(
                    stage1["irHash"],
                    stage2["irHash"],
                    f"Non-deterministic output between Stage 1 and Stage 2 for {mod_name}",
                )
                verify_normalized_ir(stage1["ir"])


if __name__ == "__main__":
    unittest.main()
