"""Operating-system and Python runtime sandbox for isolated DPL execution.

Applies:
  1. POSIX resource limits (RLIMIT_CPU, RLIMIT_FSIZE, RLIMIT_AS, RLIMIT_CORE, RLIMIT_NOFILE).
  2. Environment variable scrubbing (os.environ.clear()) before executing user code.
  3. Irreversible PEP 578 sys.addaudithook() denying filesystem open, subprocess/shell,
     sockets/network, ctypes, dynamic eval/exec/compile, and post-boot imports.

Note: Call apply_sandbox() ONLY AFTER all trusted `dpl.*` modules have been imported.
"""

import os
import sys
from typing import Any, Dict, Tuple

DEFAULT_CPU_SECONDS = 2
DEFAULT_MEMORY_BYTES = 256 * 1024 * 1024  # 256 MB virtual address space cap
DEFAULT_MAX_OPEN_FILES = 16

# Audit event prefixes / exact names blocked during user DPL execution
_BLOCKED_EXACT = frozenset(
    {
        "open",
        "exec",
        "compile",
        "code.__new__",
        "import",
        "os.system",
        "os.popen",
        "os.fork",
        "os.forkpty",
        "os.spawn",
        "os.exec",
        "os.kill",
        "os.listdir",
        "os.scandir",
        "os.walk",
        "os.mkdir",
        "os.rmdir",
        "os.remove",
        "os.unlink",
        "os.rename",
        "os.chmod",
        "os.chown",
        "os.symlink",
        "os.link",
        "os.truncate",
        "os.chdir",
        "os.putenv",
        "os.unsetenv",
        "glob.glob",
        "pty.spawn",
        "webbrowser.open",
    }
)

_BLOCKED_PREFIXES = (
    "subprocess.",
    "socket.",
    "ctypes.",
    "shutil.",
    "urllib.",
    "http.",
    "ftplib.",
    "smtplib.",
    "telnetlib.",
    "imaplib.",
    "poplib.",
    "ssl.",
    "mmap.",
    "winreg.",
    "fcntl.",
    "posix.",
)

_HOOK_INSTALLED = False


class SandboxViolationError(PermissionError):
    """Raised when code inside the sandboxed process attempts a forbidden OS operation."""


def _sandbox_audit_hook(event: str, _args: Tuple[Any, ...]) -> None:
    if event in _BLOCKED_EXACT or event.startswith(_BLOCKED_PREFIXES):
        raise SandboxViolationError(f"Sandbox blocked restricted operation: '{event}'.")


def apply_sandbox(
    cpu_seconds: int = DEFAULT_CPU_SECONDS,
    memory_bytes: int = DEFAULT_MEMORY_BYTES,
    max_open_files: int = DEFAULT_MAX_OPEN_FILES,
    install_audit_hook: bool = True,
    scrub_env: bool = True,
) -> Dict[str, Any]:
    """Lock down the current Python process before interpreting untrusted DPL code."""
    global _HOOK_INSTALLED
    applied: Dict[str, Any] = {
        "cpuLimitSec": None,
        "memoryLimitBytes": None,
        "fileSizeLimitBytes": None,
        "coreLimitBytes": None,
        "noFileLimit": None,
        "envScrubbed": False,
        "auditHookInstalled": _HOOK_INSTALLED,
    }

    try:
        import resource

        def _set_limit(res_name: str, limit: int, key: str) -> None:
            res_id = getattr(resource, res_name, None)
            if res_id is None:
                return
            try:
                soft, hard = resource.getrlimit(res_id)
                target_hard = limit if hard == resource.RLIM_INFINITY else min(limit, hard)
                target_soft = min(limit, target_hard)
                resource.setrlimit(res_id, (target_soft, target_hard))
                applied[key] = target_soft
            except (ValueError, OSError):
                pass

        _set_limit("RLIMIT_CPU", cpu_seconds, "cpuLimitSec")
        _set_limit("RLIMIT_FSIZE", 0, "fileSizeLimitBytes")
        _set_limit("RLIMIT_CORE", 0, "coreLimitBytes")
        _set_limit("RLIMIT_AS", memory_bytes, "memoryLimitBytes")
        _set_limit("RLIMIT_NOFILE", max_open_files, "noFileLimit")
    except ImportError:
        pass

    if scrub_env:
        os.environ.clear()
        applied["envScrubbed"] = True

    if install_audit_hook and not _HOOK_INSTALLED:
        sys.addaudithook(_sandbox_audit_hook)
        _HOOK_INSTALLED = True
        applied["auditHookInstalled"] = True

    return applied
