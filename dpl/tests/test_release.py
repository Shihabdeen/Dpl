"""Phase 10 — DPL v1.0.0 Release Verification & Reproducible Build Tests."""

import importlib.util
import json
import os
import tempfile
import unittest

import dpl
from dpl.android_backend import KotlinComposeAndroidBackend
from dpl.cli import compile_and_run
from dpl.ir import IRGenerator
from dpl.lexer import Lexer
from dpl.parser import Parser
from dpl.semantic import SemanticAnalyzer
from dpl.vm import IRVerifier
from dpl.web_backend import ES2022WebBackend

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DOCS_DIR = os.path.join(REPO_ROOT, "docs")
EXAMPLES_DIR = os.path.join(REPO_ROOT, "examples")
BUILD_SCRIPT = os.path.join(REPO_ROOT, "scripts", "build_release.py")

REQUIRED_DOCS = [
    "DPL_SPEC_v1.0.md",
    "DPL_GRAMMAR.ebnf",
    "DPL_IR_SPEC.md",
    "DPL_STDLIB.md",
    "DPL_DATABASE_ENGINE.md",
    "DPL_WEB_COMPILER.md",
    "DPL_ANDROID_ENGINE.md",
    "DPL_MIGRATION_v0.1_to_v1.0.md",
    "DPL_RELEASE_NOTES_v1.0.md",
]

REQUIRED_EXAMPLES = [
    "01_hello_dolphin.dpl",
    "02_student_gradebook_stdlib.dpl",
    "03_student_database.dpl",
    "04_ai_assistant.dpl",
    "05_fibonacci_web_android.dpl",
]


class TestDPLv1Release(unittest.TestCase):
    def test_01_version_metadata_matches_v1(self) -> None:
        self.assertEqual(dpl.__version__, "1.0.0")
        self.assertEqual(dpl.__language_version__, "1.0")
        self.assertEqual(dpl.__spec_status__, "frozen")
        with open(os.path.join(REPO_ROOT, "package.json"), "r", encoding="utf-8") as fh:
            pkg = json.load(fh)
        self.assertEqual(pkg["version"], "1.0.0")

    def test_02_all_frozen_docs_present_and_non_empty(self) -> None:
        readme_path = os.path.join(REPO_ROOT, "README.md")
        self.assertTrue(os.path.isfile(readme_path))
        self.assertGreater(os.path.getsize(readme_path), 500)
        for doc in REQUIRED_DOCS:
            path = os.path.join(DOCS_DIR, doc)
            with self.subTest(doc=doc):
                self.assertTrue(os.path.isfile(path), f"Missing required doc: {doc}")
                self.assertGreater(os.path.getsize(path), 200)

    def test_03_all_example_apps_parse_and_pass_semantic_analysis(self) -> None:
        for fname in REQUIRED_EXAMPLES:
            path = os.path.join(EXAMPLES_DIR, fname)
            with self.subTest(example=fname):
                self.assertTrue(os.path.isfile(path), f"Missing example: {fname}")
                with open(path, "r", encoding="utf-8") as fh:
                    src = fh.read()
                tokens = Lexer(src).tokenize()
                prog = Parser(tokens, require_start=True).parse()
                sem = SemanticAnalyzer().analyze(prog)
                self.assertTrue(sem["valid"], f"Semantic errors in {fname}: {sem['errors']}")
                ir = IRGenerator().generate(prog)
                IRVerifier().verify(ir)

    def test_04_runnable_examples_match_ast_and_vm(self) -> None:
        cases = [
            ("01_hello_dolphin.dpl", [], ["Hello from Dolphin 1.0.0"]),
            ("02_student_gradebook_stdlib.dpl", [], None),
            ("03_student_database.dpl", ["db"], ["2", "Ada 98", "Grace 95"]),
            ("05_fibonacci_web_android.dpl", [], ["0", "1", "1", "2", "3", "5", "8", "13"]),
        ]
        for fname, perms, expected in cases:
            with self.subTest(example=fname):
                with open(os.path.join(EXAMPLES_DIR, fname), "r", encoding="utf-8") as fh:
                    src = fh.read()
                ast_res = compile_and_run(src, mode="ast", permissions=perms)
                vm_res = compile_and_run(src, mode="vm", permissions=perms)
                self.assertTrue(ast_res["ok"], f"AST failed for {fname}: {ast_res['errors']}")
                self.assertTrue(vm_res["ok"], f"VM failed for {fname}: {vm_res['errors']}")
                self.assertEqual(ast_res["output"], vm_res["output"])
                if expected is not None:
                    self.assertEqual(ast_res["output"], expected)

    def test_05_portable_example_compiles_for_web_and_android(self) -> None:
        with open(os.path.join(EXAMPLES_DIR, "05_fibonacci_web_android.dpl"), "r", encoding="utf-8") as fh:
            src = fh.read()
        tokens = Lexer(src).tokenize()
        prog = Parser(tokens, require_start=True).parse()
        ir = IRGenerator().generate(prog)

        web_artifacts = ES2022WebBackend().emit(prog.app_name, ir)
        self.assertGreaterEqual(len(web_artifacts), 3)

        android_artifacts = KotlinComposeAndroidBackend().emit(prog.app_name, ir)
        self.assertGreaterEqual(len(android_artifacts), 5)

    def test_06_reproducible_release_build_is_deterministic(self) -> None:
        spec = importlib.util.spec_from_file_location("build_release", BUILD_SCRIPT)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            r1 = mod.build_reproducible_release(d1, repo_root=REPO_ROOT)
            r2 = mod.build_reproducible_release(d2, repo_root=REPO_ROOT)
            self.assertEqual(r1["archiveSha256"], r2["archiveSha256"])
            self.assertEqual(r1["manifestSha256"], r2["manifestSha256"])
            self.assertEqual(r1["fileCount"], r2["fileCount"])
            self.assertGreater(r1["fileCount"], 25)
            with open(r1["manifestPath"], "r", encoding="utf-8") as fh:
                manifest = json.load(fh)
            self.assertEqual(manifest["version"], "1.0.0")
            self.assertEqual(manifest["targets"]["hardwareBackend"], "not-implemented-deferred-phase-8")


if __name__ == "__main__":
    unittest.main()
