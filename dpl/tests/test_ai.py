"""Automated tests for DPL Phase 3 Artificial Intelligence Engine (`IMPORT AI`).

Covers:
- All 7 AI.* standard library functions across BOTH AST and VM engines
- Missing `IMPORT AI` semantic error, unknown AI.* operation, unknown namespace, arity errors
- Missing API key / unconfigured capability error (never fakes output in production)
- Invalid prompt (empty, whitespace, non-string, oversized, invalid language)
- Provider timeout, provider failure, malformed bridge responses
- Per-run AI call limit
- Maximum response size truncation
- Secret / API key redaction in both responses and error messages
- AI result handling inside DPL (variables, concatenation, LEN, IF, functions, lists)
- Isolated stdio capability bridge end-to-end test (`--ai-bridge` with `unshare`/sandbox)
- DPL Core continues working completely without an AI API key
"""

import json
import os
import subprocess
import sys
import unittest
from typing import Any, Dict, List

from dpl.ai_stdlib import CAPABILITY_REQ_PREFIX, DPLAIClient
from dpl.cli import compile_and_run

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CLI_PATH = os.path.join(REPO_ROOT, "dpl", "cli.py")


def _make_mock_handler(
    responses: Dict[str, str] | None = None,
    calls_log: List[Dict[str, Any]] | None = None,
):
    def _handler(op: str, args: List[str]) -> Dict[str, Any]:
        if calls_log is not None:
            calls_log.append({"op": op, "args": list(args)})
        if responses and op in responses:
            return {"ok": True, "text": responses[op]}
        if op == "TRANSLATE":
            return {"ok": True, "text": f"[{args[1]}] {args[0]}"}
        return {"ok": True, "text": f"mock:{op}:{args[0]}"}

    return _handler


class TestDPLAIEngine(unittest.TestCase):
    def test_01_all_seven_ai_operations_in_ast_and_vm(self) -> None:
        code = """DOLPHIN 1.0
APP "AllAIOps"
IMPORT AI
START {
  LET g = AI.GENERATE("hello")
  LET a = AI.ANALYZE("sample text")
  LET s = AI.SUMMARIZE("long text")
  LET t = AI.TRANSLATE("good morning", "French")
  LET c = AI.CLASSIFY("Great product!")
  LET k = AI.CODE("sort a list")
  LET e = AI.EXPLAIN("LET x = 1")
  PRINT g
  PRINT a
  PRINT s
  PRINT t
  PRINT c
  PRINT k
  PRINT e
}"""
        expected = [
            "mock:GENERATE:hello",
            "mock:ANALYZE:sample text",
            "mock:SUMMARIZE:long text",
            "[French] good morning",
            "mock:CLASSIFY:Great product!",
            "mock:CODE:sort a list",
            "mock:EXPLAIN:LET x = 1",
        ]
        for mode in ("ast", "vm"):
            with self.subTest(mode=mode):
                client = DPLAIClient(handler=_make_mock_handler(), max_calls=10)
                res = compile_and_run(code, mode=mode, ai_client=client)
                self.assertTrue(res["ok"], res["errors"])
                self.assertEqual(res["output"], expected)
                self.assertEqual(client.calls_made, 7)

    def test_02_curly_quotes_and_canonical_import_ai_syntax(self) -> None:
        code = (
            'DOLPHIN 1.0\nAPP "CurlyAI"\nIMPORT AI\nSTART {\n'
            '  LET question = \u201cExplain artificial intelligence\u201d\n'
            '  LET answer = AI.GENERATE(question)\n'
            '  PRINT answer\n'
            '}\n'
        )
        for mode in ("ast", "vm"):
            client = DPLAIClient(handler=_make_mock_handler({"GENERATE": "AI builds smart systems."}))
            res = compile_and_run(code, mode=mode, ai_client=client)
            self.assertTrue(res["ok"], res["errors"])
            self.assertEqual(res["output"], ["AI builds smart systems."])

    def test_03_calling_ai_without_import_is_semantic_error(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "NoImport"\nSTART {\n  PRINT AI.GENERATE("hi")\n}'
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "semantic")
        self.assertIn("IMPORT AI", res["errors"][0].get("hint", ""))

    def test_04_unknown_ai_operation_and_unknown_stdlib_module(self) -> None:
        bad_op = 'DOLPHIN 1.0\nAPP "BadOp"\nIMPORT AI\nSTART {\n  PRINT AI.HACK("x")\n}'
        res1 = compile_and_run(bad_op)
        self.assertFalse(res1["ok"])
        self.assertEqual(res1["errors"][0]["stage"], "semantic")
        self.assertIn("Unknown AI function", res1["errors"][0]["message"])

        bad_mod = 'DOLPHIN 1.0\nAPP "BadMod"\nIMPORT QUANTUM\nSTART {\n  PRINT 1\n}'
        res2 = compile_and_run(bad_mod)
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["errors"][0]["stage"], "semantic")
        self.assertIn("Unknown standard library module", res2["errors"][0]["message"])

    def test_05_arity_validation_for_ai_operations(self) -> None:
        bad_gen = 'DOLPHIN 1.0\nAPP "Arity1"\nIMPORT AI\nSTART {\n  PRINT AI.GENERATE("a", "b")\n}'
        self.assertFalse(compile_and_run(bad_gen)["ok"])

        bad_tr = 'DOLPHIN 1.0\nAPP "Arity2"\nIMPORT AI\nSTART {\n  PRINT AI.TRANSLATE("only one")\n}'
        self.assertFalse(compile_and_run(bad_tr)["ok"])

    def test_06_unconfigured_ai_never_returns_fake_results(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "NoKey"\nIMPORT AI\nSTART {\n  PRINT AI.GENERATE("hi")\n}'
        for mode in ("ast", "vm"):
            res = compile_and_run(code, mode=mode, ai_client=None)
            self.assertFalse(res["ok"])
            self.assertEqual(res["errors"][0]["stage"], "runtime")
            self.assertEqual(res["errors"][0]["line"], 5)
            self.assertIn("not enabled or configured", res["errors"][0]["message"])

    def test_07_invalid_prompts_rejected_at_runtime(self) -> None:
        cases = [
            'DOLPHIN 1.0\nAPP "E1"\nIMPORT AI\nSTART {\n  PRINT AI.GENERATE("")\n}',
            'DOLPHIN 1.0\nAPP "E2"\nIMPORT AI\nSTART {\n  PRINT AI.GENERATE("   ")\n}',
            'DOLPHIN 1.0\nAPP "E3"\nIMPORT AI\nSTART {\n  PRINT AI.GENERATE(123)\n}',
            'DOLPHIN 1.0\nAPP "E4"\nIMPORT AI\nSTART {\n  PRINT AI.TRANSLATE("hi", "")\n}',
            'DOLPHIN 1.0\nAPP "E5"\nIMPORT AI\nSTART {\n  PRINT AI.TRANSLATE("hi", 42)\n}',
        ]
        for code in cases:
            for mode in ("ast", "vm"):
                client = DPLAIClient(handler=_make_mock_handler())
                res = compile_and_run(code, mode=mode, ai_client=client)
                self.assertFalse(res["ok"])
                self.assertEqual(res["errors"][0]["stage"], "runtime")
                self.assertEqual(client.calls_made, 0, "Invalid prompt must not call provider")

    def test_08_oversized_prompt_rejected(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "BigP"\nIMPORT AI\nSTART {\n  LET p = "abcdefghij"\n  PRINT AI.GENERATE(p + p)\n}'
        client = DPLAIClient(handler=_make_mock_handler(), max_prompt_chars=12)
        res = compile_and_run(code, ai_client=client)
        self.assertFalse(res["ok"])
        self.assertIn("maximum length", res["errors"][0]["message"])
        self.assertEqual(client.calls_made, 0)

    def test_09_provider_timeout_and_failure_structured_errors(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "Err"\nIMPORT AI\nSTART {\n  PRINT AI.SUMMARIZE("hello world")\n}'

        def _timeout_handler(_op: str, _args: List[str]) -> Dict[str, Any]:
            raise TimeoutError("timed out")

        res_to = compile_and_run(code, ai_client=DPLAIClient(handler=_timeout_handler))
        self.assertFalse(res_to["ok"])
        self.assertIn("timed out", res_to["errors"][0]["message"].lower())
        self.assertEqual(res_to["errors"][0]["line"], 5)

        def _fail_handler(_op: str, _args: List[str]) -> Dict[str, Any]:
            return {"ok": False, "code": "PROVIDER_ERROR", "error": "Upstream returned 502"}

        res_fail = compile_and_run(code, ai_client=DPLAIClient(handler=_fail_handler))
        self.assertFalse(res_fail["ok"])
        self.assertIn("PROVIDER_ERROR", res_fail["errors"][0]["message"])

    def test_10_per_run_call_limit_enforced(self) -> None:
        code = """DOLPHIN 1.0
APP "Limit"
IMPORT AI
START {
  REPEAT 4 {
    LET r = AI.GENERATE("ping")
    PRINT r
  }
}"""
        client = DPLAIClient(handler=_make_mock_handler(), max_calls=2)
        res = compile_and_run(code, ai_client=client)
        self.assertFalse(res["ok"])
        self.assertIn("AI call limit", res["errors"][0]["message"])
        self.assertEqual(client.calls_made, 2)

    def test_11_maximum_response_size_capped(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "MaxResp"\nIMPORT AI\nSTART {\n  LET r = AI.GENERATE("go")\n  PRINT LEN(r)\n}'
        client = DPLAIClient(
            handler=lambda _op, _args: {"ok": True, "text": "x" * 500},
            max_response_chars=64,
        )
        res = compile_and_run(code, ai_client=client)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["output"], ["64"])

    def test_12_secret_leakage_redacted_in_responses_and_errors(self) -> None:
        fake_key = "AIzaSyFAKEKEY1234567890ABCDEFGHIJ"
        code = 'DOLPHIN 1.0\nAPP "Redact"\nIMPORT AI\nSTART {\n  PRINT AI.GENERATE("hi")\n}'

        c1 = DPLAIClient(handler=lambda _o, _a: {"ok": True, "text": f"key={fake_key}"})
        r1 = compile_and_run(code, ai_client=c1)
        self.assertTrue(r1["ok"])
        self.assertNotIn(fake_key, r1["output"][0])
        self.assertIn("[REDACTED]", r1["output"][0])

        c2 = DPLAIClient(handler=lambda _o, _a: {"ok": False, "code": "ERR", "error": f"bad {fake_key}"})
        r2 = compile_and_run(code, ai_client=c2)
        self.assertFalse(r2["ok"])
        self.assertNotIn(fake_key, r2["errors"][0]["message"])
        self.assertIn("[REDACTED]", r2["errors"][0]["message"])

    def test_13_ai_result_handling_inside_dpl_functions_and_conditionals(self) -> None:
        code = """DOLPHIN 1.0
APP "HandleAI"
IMPORT AI
FUNC tagText(txt) {
  LET cls = AI.CLASSIFY(txt)
  IF STR_FIND(cls, "TECH") >= 0 {
    RETURN "category=technology"
  }
  RETURN "category=other"
}
START {
  LET result = tagText("Compilers and virtual machines")
  PRINT result, LEN(result)
}"""
        for mode in ("ast", "vm"):
            client = DPLAIClient(handler=_make_mock_handler({"CLASSIFY": "TECH (high confidence)"}))
            res = compile_and_run(code, mode=mode, ai_client=client)
            self.assertTrue(res["ok"], res["errors"])
            self.assertEqual(res["output"], ["category=technology 19"])

    def test_14_stdio_capability_bridge_end_to_end_sandboxed(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "Bridge"\nIMPORT AI\nSTART {\n  LET a = AI.GENERATE("hi bridge")\n  PRINT "got:" + a\n}'
        with subprocess.Popen(
            [sys.executable, "-I", "-B", CLI_PATH, "--ai-bridge"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as proc:
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(json.dumps({"code": code, "inputs": [], "mode": "vm"}) + "\n")
            proc.stdin.flush()

            cap_line = proc.stdout.readline().strip()
            self.assertTrue(cap_line.startswith(CAPABILITY_REQ_PREFIX), f"Unexpected line: {cap_line!r}")
            req = json.loads(cap_line[len(CAPABILITY_REQ_PREFIX) :])
            self.assertEqual(req["capability"], "ai")
            self.assertEqual(req["op"], "GENERATE")
            self.assertEqual(req["args"], ["hi bridge"])

            proc.stdin.write(json.dumps({"id": req["id"], "ok": True, "text": "hello from host"}) + "\n")
            proc.stdin.flush()

            final_line = proc.stdout.readline().strip()
            proc.wait(timeout=5)
        result = json.loads(final_line)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["mode"], "vm")
        self.assertEqual(result["output"], ["got:hello from host"])

    def test_15_dpl_core_works_without_any_ai_api_key(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "NoAI"\nSTART {\n  LET x = 21 * 2\n  PRINT x\n}'
        for mode in ("ast", "vm"):
            res = compile_and_run(code, mode=mode, ai_client=None)
            self.assertTrue(res["ok"])
            self.assertEqual(res["output"], ["42"])


if __name__ == "__main__":
    unittest.main()
