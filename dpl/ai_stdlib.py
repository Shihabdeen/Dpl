"""DPL AI Standard Library (`IMPORT AI`).

Provides the 7 modular AI capability functions exposed to DPL programs:
  1. AI.GENERATE(prompt)
  2. AI.ANALYZE(text)
  3. AI.SUMMARIZE(text)
  4. AI.TRANSLATE(text, language)
  5. AI.CLASSIFY(text)
  6. AI.CODE(prompt)
  7. AI.EXPLAIN(code)

Security invariant:
This module NEVER performs network I/O and NEVER reads API keys or environment
variables. Every call is validated and routed through an explicit capability
handler (the host-mediated stdio bridge in isolated production runs, or an
injected mock handler during unit tests). It never fabricates simulated AI
answers in production.
"""

import json
import re
import sys
from typing import Any, Callable, Dict, List, Optional, Tuple

from .errors import DPLRuntimeError

CAPABILITY_REQ_PREFIX = "__DPL_CAP_REQ__"

MAX_AI_CALLS_PER_RUN = 5
MAX_AI_PROMPT_CHARS = 8_000
MAX_AI_LANGUAGE_CHARS = 64
MAX_AI_RESPONSE_CHARS = 12_000

# Supported standard-library module imports (`IMPORT <IDENT>`)
STDLIB_MODULES = {"AI"}

# operation -> (min_args, max_args, description)
AI_OPERATIONS: Dict[str, Tuple[int, int, str]] = {
    "AI.GENERATE": (1, 1, "Generates a text response for the given prompt."),
    "AI.ANALYZE": (1, 1, "Analyzes the structure, themes, and key points of text."),
    "AI.SUMMARIZE": (1, 1, "Produces a concise summary of the given text."),
    "AI.TRANSLATE": (2, 2, "Translates text into the specified target language."),
    "AI.CLASSIFY": (1, 1, "Classifies text into a category with brief reasoning."),
    "AI.CODE": (1, 1, "Generates clean code for the requested programming task."),
    "AI.EXPLAIN": (1, 1, "Explains what the given source code does."),
}

_SECRET_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"\bsk-[0-9A-Za-z\-_]{16,}\b"),
    re.compile(r"\bgh[pousr]_[0-9A-Za-z]{20,}\b"),
    re.compile(r"\bBearer\s+[0-9A-Za-z\-_.~+/]+=*", re.IGNORECASE),
    re.compile(r"GEMINI_API_KEY\s*=\s*\S+", re.IGNORECASE),
)

AIHandler = Callable[[str, List[str]], Dict[str, Any]]


def redact_secrets(text: str) -> str:
    """Scrub known API key / token patterns so credentials can never enter DPL state."""
    cleaned = text
    for pat in _SECRET_PATTERNS:
        cleaned = pat.sub("[REDACTED]", cleaned)
    return cleaned


class DPLAIClient:
    """Validated, quota-bounded AI standard library client used by AST & VM engines."""

    def __init__(
        self,
        handler: Optional[AIHandler] = None,
        max_calls: int = MAX_AI_CALLS_PER_RUN,
        max_prompt_chars: int = MAX_AI_PROMPT_CHARS,
        max_response_chars: int = MAX_AI_RESPONSE_CHARS,
    ) -> None:
        self._handler = handler
        self.max_calls = max_calls
        self.max_prompt_chars = max_prompt_chars
        self.max_response_chars = max_response_chars
        self.calls_made = 0

    def invoke(self, callee: str, args: List[Any], line: int = 1, column: int = 1) -> str:
        spec = AI_OPERATIONS.get(callee)
        if spec is None:
            raise DPLRuntimeError(
                f"Unknown AI function '{callee}'.",
                line=line,
                column=column,
                hint="Supported functions: AI.GENERATE, AI.ANALYZE, AI.SUMMARIZE, AI.TRANSLATE, AI.CLASSIFY, AI.CODE, AI.EXPLAIN.",
            )

        min_a, max_a, _ = spec
        if len(args) < min_a or len(args) > max_a:
            expected = f"{min_a}" if min_a == max_a else f"{min_a}..{max_a}"
            raise DPLRuntimeError(
                f"{callee}() expects {expected} argument(s), got {len(args)}.",
                line=line,
                column=column,
            )

        str_args: List[str] = []
        for idx, arg in enumerate(args):
            if not isinstance(arg, str):
                raise DPLRuntimeError(
                    f"{callee}() argument {idx + 1} must be a STRING.",
                    line=line,
                    column=column,
                )
            trimmed = arg.strip()
            if not trimmed:
                label = "language" if (callee == "AI.TRANSLATE" and idx == 1) else "prompt/text"
                raise DPLRuntimeError(
                    f"{callee}() {label} cannot be empty.",
                    line=line,
                    column=column,
                )
            if callee == "AI.TRANSLATE" and idx == 1:
                if len(trimmed) > MAX_AI_LANGUAGE_CHARS:
                    raise DPLRuntimeError(
                        f"AI.TRANSLATE() target language exceeds maximum length of {MAX_AI_LANGUAGE_CHARS} characters.",
                        line=line,
                        column=column,
                    )
            elif len(arg) > self.max_prompt_chars:
                raise DPLRuntimeError(
                    f"{callee}() input exceeds maximum length of {self.max_prompt_chars:,} characters.",
                    line=line,
                    column=column,
                )
            str_args.append(trimmed)

        if self.calls_made >= self.max_calls:
            raise DPLRuntimeError(
                f"AI call limit ({self.max_calls} calls per program run) exceeded.",
                line=line,
                column=column,
                hint="Reduce the number of AI.* calls in a single execution.",
            )

        if self._handler is None:
            raise DPLRuntimeError(
                "AI capability is not enabled or configured for this execution.",
                line=line,
                column=column,
                hint="Configure GEMINI_API_KEY on the server and run via the IDE execution service.",
            )

        op = callee.split(".", 1)[1]
        self.calls_made += 1
        try:
            response = self._handler(op, str_args)
        except DPLRuntimeError:
            raise
        except TimeoutError:
            raise DPLRuntimeError(
                f"{callee}() request timed out waiting for AI provider.",
                line=line,
                column=column,
            )
        except Exception:
            raise DPLRuntimeError(
                f"{callee}() failed due to an AI capability bridge error.",
                line=line,
                column=column,
            )

        if not isinstance(response, dict):
            raise DPLRuntimeError(
                f"{callee}() received malformed capability response.",
                line=line,
                column=column,
            )

        if not response.get("ok"):
            raw_err = str(response.get("error") or "AI request failed.")
            code = str(response.get("code") or "AI_ERROR")
            safe_err = redact_secrets(raw_err)
            raise DPLRuntimeError(
                f"{callee}() [{code}]: {safe_err}",
                line=line,
                column=column,
            )

        text = response.get("text")
        if not isinstance(text, str):
            raise DPLRuntimeError(
                f"{callee}() provider returned a non-text response.",
                line=line,
                column=column,
            )

        safe_text = redact_secrets(text)
        if len(safe_text) > self.max_response_chars:
            safe_text = safe_text[: self.max_response_chars]
        return safe_text


def create_stdio_ai_handler() -> AIHandler:
    """Creates a host-mediated capability handler over stdout/stdin NDJSON lines.

    The isolated Python process stays completely offline (`unshare -rn`) with zero
    API keys; the trusted Express host fulfills requests via `server/ai.ts`.
    """
    counter = [0]

    def _handle(op: str, args: List[str]) -> Dict[str, Any]:
        counter[0] += 1
        req_id = counter[0]
        packet = {
            "id": req_id,
            "capability": "ai",
            "op": op,
            "args": args,
        }
        sys.stdout.write(CAPABILITY_REQ_PREFIX + json.dumps(packet, ensure_ascii=False) + "\n")
        sys.stdout.flush()

        reply_line = sys.stdin.readline()
        if not reply_line:
            return {
                "ok": False,
                "code": "BRIDGE_CLOSED",
                "error": "AI capability bridge closed before returning a response.",
            }
        try:
            reply = json.loads(reply_line)
        except json.JSONDecodeError:
            return {
                "ok": False,
                "code": "BRIDGE_INVALID_JSON",
                "error": "AI capability bridge returned malformed JSON.",
            }
        if not isinstance(reply, dict) or reply.get("id") != req_id:
            return {
                "ok": False,
                "code": "BRIDGE_MISMATCH",
                "error": "AI capability response ID did not match request.",
            }
        return reply

    return _handle
