"""Phase 1 Security Foundation automated test suite for DPL execution sandbox."""

import json
import os
import re
import subprocess
import sys
import unittest

from dpl.cli import compile_and_run

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CLI_PATH = os.path.join(REPO_ROOT, "dpl", "cli.py")


class TestDPLSecurityFoundation(unittest.TestCase):
    # --- 1. Attempted shell access ---

    def test_dpl_blocks_shell_function_calls(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "ShellTry"\nSTART {\n  system("id")\n}\n'
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "semantic")

    def test_sandbox_audit_hook_blocks_os_system_and_subprocess(self) -> None:
        probe = (
            "import os, subprocess, sys\n"
            f"sys.path.insert(0, {REPO_ROOT!r})\n"
            "from dpl.sandbox import apply_sandbox, SandboxViolationError\n"
            "apply_sandbox()\n"
            "blocked = []\n"
            "try:\n"
            "    os.system('echo PWN')\n"
            "except SandboxViolationError:\n"
            "    blocked.append('os.system')\n"
            "try:\n"
            "    subprocess.Popen(['/bin/true'])\n"
            "except SandboxViolationError:\n"
            "    blocked.append('subprocess.Popen')\n"
            "print(','.join(blocked))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-c", probe],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        self.assertEqual(proc.stdout.strip(), "os.system,subprocess.Popen")

    # --- 2. Attempted file access ---

    def test_dpl_blocks_file_open_calls(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "FileTry"\nSTART {\n  LET f = open("/etc/passwd")\n  PRINT f\n}\n'
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "semantic")

    def test_sandbox_audit_hook_blocks_filesystem_open_and_listdir(self) -> None:
        probe = (
            "import os, sys\n"
            f"sys.path.insert(0, {REPO_ROOT!r})\n"
            "from dpl.sandbox import apply_sandbox, SandboxViolationError\n"
            "apply_sandbox()\n"
            "blocked = []\n"
            "try:\n"
            "    open('/etc/passwd', 'r')\n"
            "except SandboxViolationError:\n"
            "    blocked.append('open')\n"
            "try:\n"
            "    os.listdir('/')\n"
            "except SandboxViolationError:\n"
            "    blocked.append('listdir')\n"
            "print(','.join(blocked))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-c", probe],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        self.assertEqual(proc.stdout.strip(), "open,listdir")

    # --- 3. Attempted network & eval access ---

    def test_sandbox_audit_hook_blocks_socket_and_eval(self) -> None:
        probe = (
            "import socket, sys\n"
            f"sys.path.insert(0, {REPO_ROOT!r})\n"
            "from dpl.sandbox import apply_sandbox, SandboxViolationError\n"
            "apply_sandbox()\n"
            "blocked = []\n"
            "try:\n"
            "    socket.socket()\n"
            "except SandboxViolationError:\n"
            "    blocked.append('socket')\n"
            "try:\n"
            "    compile('1+1', '<x>', 'eval')\n"
            "except SandboxViolationError:\n"
            "    blocked.append('compile')\n"
            "print(','.join(blocked))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-c", probe],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        self.assertEqual(proc.stdout.strip(), "socket,compile")

    # --- 4. Environment variable scrubbing & RLIMIT_AS memory cap ---

    def test_sandbox_scrubs_environment_and_sets_memory_limit(self) -> None:
        probe = (
            "import os, resource, sys\n"
            f"sys.path.insert(0, {REPO_ROOT!r})\n"
            "from dpl.sandbox import apply_sandbox\n"
            "info = apply_sandbox()\n"
            "soft_as, _ = resource.getrlimit(resource.RLIMIT_AS)\n"
            "print(len(os.environ), 'GEMINI_API_KEY' in os.environ, soft_as > 0, info['auditHookInstalled'])\n"
        )
        env = dict(os.environ)
        env["GEMINI_API_KEY"] = "AIzaSyFAKE_TEST_SECRET_VALUE_123456789"
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-c", probe],
            capture_output=True,
            text=True,
            env=env,
            timeout=5,
            check=True,
        )
        self.assertEqual(proc.stdout.strip(), "0 False True True")

    # --- 5. Oversized input ---

    def test_oversized_source_rejected_by_lexer(self) -> None:
        huge = 'DOLPHIN 1.0\nAPP "Huge"\nSTART {\n  LET s = "' + ("A" * 70_000) + '"\n}\n'
        res = compile_and_run(huge)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "lexer")
        self.assertIn("maximum allowed size", res["errors"][0]["message"])

    def test_oversized_stdin_payload_rejected_by_cli(self) -> None:
        payload = json.dumps({"code": "A" * 140_000})
        proc = subprocess.run(
            [sys.executable, "-I", "-B", CLI_PATH],
            input=payload,
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        self.assertFalse(data["ok"])
        self.assertIn("exceeds maximum size", data["errors"][0]["message"])

    # --- 6. Infinite loops ---

    def test_infinite_while_loop_terminated(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "InfWhile"\nSTART {\n  LET x = 0\n  WHILE TRUE {\n    x = x + 1\n  }\n}\n'
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "runtime")
        self.assertIn("limit", res["errors"][0]["message"])

    # --- 7. Excessive recursion ---

    def test_mutual_recursion_terminated(self) -> None:
        code = """
DOLPHIN 1.0
APP "MutualRec"
FUNC a(n) { RETURN b(n + 1) }
FUNC b(n) { RETURN a(n + 1) }
START {
  PRINT a(0)
}
"""
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "runtime")
        self.assertIn("stack depth", res["errors"][0]["message"])

    # --- 8. Excessive output (line count and byte size) ---

    def test_excessive_output_lines_terminated(self) -> None:
        code = """
DOLPHIN 1.0
APP "FloodLines"
START {
  REPEAT 1500 TIMES {
    PRINT "spam"
  }
}
"""
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "runtime")
        self.assertIn("Output line limit", res["errors"][0]["message"])

    def test_excessive_output_chars_terminated(self) -> None:
        chunk = "X" * 1000
        code = f'DOLPHIN 1.0\nAPP "FloodChars"\nSTART {{\n  LET s = "{chunk}"\n  REPEAT 400 TIMES {{\n    PRINT s\n  }}\n}}\n'
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "runtime")
        self.assertIn("Output size limit", res["errors"][0]["message"])

    def test_string_concat_bomb_terminated(self) -> None:
        code = """
DOLPHIN 1.0
APP "StrBomb"
START {
  LET s = "ABCDEFGH"
  REPEAT 20 TIMES {
    s = s + s
  }
  PRINT LEN(s)
}
"""
        res = compile_and_run(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["stage"], "runtime")
        self.assertIn("maximum length", res["errors"][0]["message"])

    # --- 9. API key & unsafe pattern leakage check across frontend & backend ---

    def test_no_api_key_or_genai_import_in_frontend(self) -> None:
        src_dir = os.path.join(REPO_ROOT, "src")
        forbidden = [
            re.compile(r"GEMINI_API_KEY"),
            re.compile(r"@google/genai"),
            re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
            re.compile(r"dangerouslySetInnerHTML"),
            re.compile(r"\.innerHTML\s*="),
        ]
        for root, _, files in os.walk(src_dir):
            for fname in files:
                if not fname.endswith((".ts", ".tsx", ".js", ".jsx")):
                    continue
                fpath = os.path.join(root, fname)
                with open(fpath, "r", encoding="utf-8") as fh:
                    content = fh.read()
                for pat in forbidden:
                    self.assertIsNone(
                        pat.search(content),
                        f"Forbidden pattern {pat.pattern!r} found in {fpath}",
                    )

    def test_server_never_enables_shell_execution(self) -> None:
        server_path = os.path.join(REPO_ROOT, "server.ts")
        with open(server_path, "r", encoding="utf-8") as fh:
            content = fh.read()
        self.assertNotIn("shell: true", content)
        self.assertIn("shell: false", content)


if __name__ == "__main__":
    unittest.main()
