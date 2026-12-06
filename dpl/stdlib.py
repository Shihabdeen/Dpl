"""Modular Native Runtime & Standard Library for Dolphin Language (DPL) Phase 4.

Provides 16 modular standard libraries (plus unified metadata for Phase 3's `AI`):

CORE:
  - STRING, NUMBER, BOOLEAN, MATH, ARRAY, LIST, MAP, TYPE, ERROR

ADVANCED:
  - FILE   (capability-gated in-memory virtual workspace; zero host disk access)
  - JSON   (depth- and size-bounded serialization/parsing)
  - DATE   (ISO-8601 calendar arithmetic without lazy Python imports)
  - TIME   (UTC timestamps and duration formatting)
  - RANDOM (isolated per-runtime PRNG with deterministic seeding)
  - MODULE (runtime registry, imports, dependency graph, version & permissions)
  - HTTP   (capability-gated restricted server-side adapter with SSRF validation)

Security invariants:
  - All imports are performed at module load time (compatible with PEP 578 audit hook).
  - Never calls `open()`, `socket`, `subprocess`, `eval`, or reads environment variables.
  - Privileged modules (`FILE`, `HTTP`) require explicit runtime permission grants.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import ipaddress
import json
import math
import random
import re
import time
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Set, Tuple
from urllib.parse import quote_plus, urlparse

from .ai_stdlib import AI_OPERATIONS
from .db_stdlib import DB_OPERATIONS, DB_STDLIB_VERSION, DatabaseManager
from .errors import DPLRuntimeError

STDLIB_VERSION = "0.4.0"
VALID_PERMISSIONS: FrozenSet[str] = frozenset({"file", "http", "db"})

MAX_STDLIB_STRING_LEN = 16_384
MAX_STDLIB_COLLECTION_ITEMS = 25_000
MAX_JSON_DEPTH = 32
MAX_VFS_FILES = 32
MAX_VFS_FILE_CHARS = 16_384
MAX_VFS_TOTAL_CHARS = 65_536
MAX_HTTP_CALLS_PER_RUN = 5
MAX_HTTP_BODY_CHARS = 8_192
MAX_HTTP_RESPONSE_CHARS = 12_000

_BLOCKED_HOSTS = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata.google.internal",
        "metadata",
    }
)
_VFS_SAFE_PATH_RE = re.compile(r"^[A-Za-z0-9._/\-]+$")

HTTPHandler = Callable[[str, str, Optional[str]], Dict[str, Any]]


def _is_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _is_error_obj(val: Any) -> bool:
    return isinstance(val, dict) and val.get("__error__") is True and "code" in val and "message" in val


def _dpl_type(val: Any) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        return "BOOLEAN"
    if isinstance(val, (int, float)):
        return "NUMBER"
    if isinstance(val, str):
        return "STRING"
    if isinstance(val, list):
        return "LIST"
    if _is_error_obj(val):
        return "ERROR"
    if isinstance(val, dict):
        return "MAP"
    return "UNKNOWN"


def _fmt(val: Any) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    if isinstance(val, list):
        return "[" + ", ".join(_fmt(v) for v in val) + "]"
    if isinstance(val, dict):
        return "{" + ", ".join(f"{k}: {_fmt(v)}" for k, v in val.items()) + "}"
    return str(val)


def _truthy(val: Any) -> bool:
    if val is None or val is False:
        return False
    if _is_num(val) and val == 0:
        return False
    if isinstance(val, (str, list, dict)) and len(val) == 0:
        return False
    return True


def _parse_version_tuple(v: str) -> Tuple[int, ...]:
    parts: List[int] = []
    for piece in str(v).strip().split("."):
        if piece.isdigit():
            parts.append(int(piece))
        else:
            break
    return tuple(parts) if parts else (0,)


def _check_json_depth(val: Any, depth: int = 0) -> None:
    if depth > MAX_JSON_DEPTH:
        raise ValueError(f"JSON nesting exceeds maximum depth of {MAX_JSON_DEPTH}.")
    if isinstance(val, list):
        for item in val:
            _check_json_depth(item, depth + 1)
    elif isinstance(val, dict):
        for v in val.values():
            _check_json_depth(v, depth + 1)


def validate_http_url(raw_url: str) -> Tuple[bool, str]:
    """Validate an outbound URL for restricted HTTP capability (SSRF-safe)."""
    if not isinstance(raw_url, str) or not raw_url.strip():
        return False, "URL must be a non-empty string."
    url = raw_url.strip()
    if len(url) > 2048:
        return False, "URL exceeds maximum length of 2048 characters."
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return False, "Only 'https://' URLs are permitted by HTTP capability."
    if parsed.username or parsed.password:
        return False, "Embedded URL credentials are forbidden."
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "URL is missing a hostname."
    if host in _BLOCKED_HOSTS or host.endswith(".local") or host.endswith(".internal"):
        return False, f"Hostname '{host}' is blocked by network policy."
    try:
        ip = ipaddress.ip_address(host)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return False, f"IP address '{host}' is in a restricted range."
    except ValueError:
        # Domain name (not raw IP) — require at least one dot
        if "." not in host:
            return False, f"Hostname '{host}' must be a fully qualified domain name."
    return True, url


class VirtualFileSystem:
    """Sandboxed, path-confined in-memory filesystem for `IMPORT FILE`.

    Never touches the host operating system filesystem.
    """

    def __init__(
        self,
        initial_files: Optional[Dict[str, str]] = None,
        max_files: int = MAX_VFS_FILES,
        max_file_chars: int = MAX_VFS_FILE_CHARS,
        max_total_chars: int = MAX_VFS_TOTAL_CHARS,
    ) -> None:
        self._files: Dict[str, str] = {}
        self.max_files = max_files
        self.max_file_chars = max_file_chars
        self.max_total_chars = max_total_chars
        if initial_files:
            for k, v in initial_files.items():
                self.write(k, str(v), line=1, col=1)

    @staticmethod
    def normalize_path(raw: str, line: int, col: int) -> str:
        if not isinstance(raw, str) or not raw.strip():
            raise DPLRuntimeError("FILE path must be a non-empty STRING.", line=line, column=col)
        p = raw.strip()
        if "\x00" in p or "\\" in p:
            raise DPLRuntimeError("FILE path contains forbidden characters.", line=line, column=col)
        if p.startswith("/"):
            raise DPLRuntimeError("Absolute FILE paths are forbidden inside sandbox.", line=line, column=col)
        if not _VFS_SAFE_PATH_RE.match(p):
            raise DPLRuntimeError(f"Invalid FILE path {p!r}.", line=line, column=col)
        segments = [seg for seg in p.split("/") if seg and seg != "."]
        if not segments or any(seg == ".." for seg in segments):
            raise DPLRuntimeError(f"FILE path traversal forbidden: {p!r}.", line=line, column=col)
        return "/".join(segments)

    def _total_chars(self) -> int:
        return sum(len(v) for v in self._files.values())

    def read(self, raw_path: str, line: int, col: int) -> str:
        key = self.normalize_path(raw_path, line, col)
        if key not in self._files:
            raise DPLRuntimeError(f"[FILE_NOT_FOUND] Virtual file '{key}' does not exist.", line=line, column=col)
        return self._files[key]

    def write(self, raw_path: str, content: str, line: int, col: int) -> int:
        key = self.normalize_path(raw_path, line, col)
        if len(content) > self.max_file_chars:
            raise DPLRuntimeError(
                f"FILE.WRITE() exceeds max file size ({self.max_file_chars:,} chars).",
                line=line,
                column=col,
            )
        if key not in self._files and len(self._files) >= self.max_files:
            raise DPLRuntimeError(
                f"Virtual filesystem file limit ({self.max_files}) exceeded.",
                line=line,
                column=col,
            )
        prev_len = len(self._files.get(key, ""))
        if self._total_chars() - prev_len + len(content) > self.max_total_chars:
            raise DPLRuntimeError(
                f"Virtual filesystem total storage limit ({self.max_total_chars:,} chars) exceeded.",
                line=line,
                column=col,
            )
        self._files[key] = content
        return len(content)

    def append(self, raw_path: str, content: str, line: int, col: int) -> int:
        key = self.normalize_path(raw_path, line, col)
        existing = self._files.get(key, "")
        return self.write(key, existing + content, line, col)

    def exists(self, raw_path: str, line: int, col: int) -> bool:
        key = self.normalize_path(raw_path, line, col)
        return key in self._files

    def delete(self, raw_path: str, line: int, col: int) -> bool:
        key = self.normalize_path(raw_path, line, col)
        if key in self._files:
            del self._files[key]
            return True
        return False

    def list_files(self, prefix: Optional[str], line: int, col: int) -> List[str]:
        if prefix is None or prefix.strip() in ("", "."):
            return sorted(self._files.keys())
        norm = self.normalize_path(prefix, line, col)
        want = norm + "/"
        return sorted(k for k in self._files.keys() if k == norm or k.startswith(want))

    def size(self, raw_path: str, line: int, col: int) -> int:
        return len(self.read(raw_path, line, col))


@dataclass(frozen=True)
class StdlibFuncSpec:
    name: str
    min_args: int
    max_args: int
    description: str


@dataclass(frozen=True)
class StdlibModuleSpec:
    name: str
    category: str  # "core" | "advanced"
    version: str
    min_dpl_version: str
    dependencies: Tuple[str, ...]
    required_permission: Optional[str]
    description: str
    functions: Dict[str, StdlibFuncSpec]


def _f(name: str, lo: int, hi: int, desc: str) -> Tuple[str, StdlibFuncSpec]:
    return name, StdlibFuncSpec(name=name, min_args=lo, max_args=hi, description=desc)


STDLIB_MODULES_SPEC: Dict[str, StdlibModuleSpec] = {
    # --- CORE MODULES ---
    "STRING": StdlibModuleSpec(
        name="STRING",
        category="core",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=(),
        required_permission=None,
        description="String manipulation, searching, slicing, and formatting utilities.",
        functions=dict(
            [
                _f("UPPER", 1, 1, "Converts string to uppercase."),
                _f("LOWER", 1, 1, "Converts string to lowercase."),
                _f("TRIM", 1, 1, "Removes leading and trailing whitespace."),
                _f("CONTAINS", 2, 2, "Returns TRUE if string contains substring."),
                _f("STARTS_WITH", 2, 2, "Returns TRUE if string starts with prefix."),
                _f("ENDS_WITH", 2, 2, "Returns TRUE if string ends with suffix."),
                _f("REPLACE", 3, 3, "Replaces all occurrences of old with new."),
                _f("SPLIT", 2, 2, "Splits string into a list by separator."),
                _f("JOIN", 2, 2, "Joins list elements using separator."),
                _f("SUBSTR", 3, 3, "Returns substring from start (inclusive) to end (exclusive)."),
                _f("LEN", 1, 1, "Returns character count of a string."),
                _f("REPEAT", 2, 2, "Repeats a string count times (bounded)."),
                _f("REVERSE", 1, 1, "Returns reversed string."),
                _f("INDEX_OF", 2, 2, "Returns first index of substring or -1."),
            ]
        ),
    ),
    "NUMBER": StdlibModuleSpec(
        name="NUMBER",
        category="core",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=(),
        required_permission=None,
        description="Numeric parsing, predicates, clamping, and conversion helpers.",
        functions=dict(
            [
                _f("PARSE", 1, 1, "Parses string/boolean/number into a NUMBER."),
                _f("IS_INT", 1, 1, "Returns TRUE if value is a whole integer NUMBER."),
                _f("IS_FLOAT", 1, 1, "Returns TRUE if value is a non-integer NUMBER."),
                _f("IS_EVEN", 1, 1, "Returns TRUE if integer number is even."),
                _f("IS_ODD", 1, 1, "Returns TRUE if integer number is odd."),
                _f("IS_FINITE", 1, 1, "Returns TRUE if number is finite (not NaN/Inf)."),
                _f("CLAMP", 3, 3, "Clamps value between min and max."),
                _f("TO_INT", 1, 1, "Truncates a number toward zero as an integer."),
                _f("TO_FLOAT", 1, 1, "Converts a number to floating-point."),
                _f("TO_FIXED", 2, 2, "Formats a number with fixed decimal digits."),
            ]
        ),
    ),
    "BOOLEAN": StdlibModuleSpec(
        name="BOOLEAN",
        category="core",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=(),
        required_permission=None,
        description="Boolean parsing, conversions, and logical combinators.",
        functions=dict(
            [
                _f("PARSE", 1, 1, "Parses 'true'/'false'/'1'/'0' or bool to BOOLEAN."),
                _f("TO_BOOL", 1, 1, "Converts any DPL value using truthiness rules."),
                _f("AND", 2, 2, "Logical conjunction of two values."),
                _f("OR", 2, 2, "Logical disjunction of two values."),
                _f("NOT", 1, 1, "Logical negation of a value."),
                _f("XOR", 2, 2, "Exclusive OR of two values."),
                _f("TO_INT", 1, 1, "Converts BOOLEAN to 1 (TRUE) or 0 (FALSE)."),
            ]
        ),
    ),
    "MATH": StdlibModuleSpec(
        name="MATH",
        category="core",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=("NUMBER",),
        required_permission=None,
        description="Mathematical constants, rounding, roots, trigonometry, and GCD.",
        functions=dict(
            [
                _f("PI", 0, 0, "Returns pi constant."),
                _f("E", 0, 0, "Returns Euler's number e."),
                _f("ABS", 1, 1, "Absolute value."),
                _f("MIN", 2, 2, "Smaller of two numbers."),
                _f("MAX", 2, 2, "Larger of two numbers."),
                _f("FLOOR", 1, 1, "Largest integer <= n."),
                _f("CEIL", 1, 1, "Smallest integer >= n."),
                _f("ROUND", 1, 2, "Rounds n to optional decimal places."),
                _f("SQRT", 1, 1, "Square root of non-negative number."),
                _f("POW", 2, 2, "Raises base to exp power (bounded)."),
                _f("SIN", 1, 1, "Sine (radians)."),
                _f("COS", 1, 1, "Cosine (radians)."),
                _f("TAN", 1, 1, "Tangent (radians)."),
                _f("LOG", 1, 1, "Natural logarithm of positive number."),
                _f("SIGN", 1, 1, "Returns -1, 0, or 1."),
                _f("GCD", 2, 2, "Greatest common divisor of two integers."),
            ]
        ),
    ),
    "ARRAY": StdlibModuleSpec(
        name="ARRAY",
        category="core",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=(),
        required_permission=None,
        description="Fixed-size indexed array creation, bounds-checked access, and slicing.",
        functions=dict(
            [
                _f("NEW", 1, 2, "Creates an array of given size filled with NULL or fill value."),
                _f("LEN", 1, 1, "Returns array length."),
                _f("GET", 2, 2, "Bounds-checked element read."),
                _f("SET", 3, 3, "Bounds-checked element write; returns array."),
                _f("SLICE", 3, 3, "Returns sub-array [start:end]."),
                _f("CONCAT", 2, 2, "Returns new array combining two arrays."),
                _f("CONTAINS", 2, 2, "Returns TRUE if array contains value."),
                _f("INDEX_OF", 2, 2, "Returns index of value or -1."),
                _f("FILL", 2, 2, "Fills all slots of array with value; returns array."),
            ]
        ),
    ),
    "LIST": StdlibModuleSpec(
        name="LIST",
        category="core",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=("ARRAY",),
        required_permission=None,
        description="Dynamic list operations, ranges, sorting, deduplication, and sums.",
        functions=dict(
            [
                _f("LEN", 1, 1, "Returns list length."),
                _f("PUSH", 2, 2, "Appends value to list and returns new length."),
                _f("POP", 1, 1, "Removes and returns last element."),
                _f("FIRST", 1, 1, "Returns first element or NULL if empty."),
                _f("LAST", 1, 1, "Returns last element or NULL if empty."),
                _f("REVERSE", 1, 1, "Returns a new reversed copy of list."),
                _f("SORT", 1, 1, "Returns a new sorted copy of homogeneous numbers or strings."),
                _f("SLICE", 3, 3, "Returns sub-list [start:end]."),
                _f("CONTAINS", 2, 2, "Returns TRUE if value is in list."),
                _f("INDEX_OF", 2, 2, "Returns first index of value or -1."),
                _f("REMOVE_AT", 2, 2, "Removes and returns element at index."),
                _f("RANGE", 2, 3, "Generates list of integers from start to end (exclusive) with optional step."),
                _f("SUM", 1, 1, "Sums a list of numbers."),
                _f("UNIQUE", 1, 1, "Returns new list with duplicates removed preserving order."),
                _f("FLATTEN", 1, 1, "Flattens one level of nested lists."),
            ]
        ),
    ),
    "MAP": StdlibModuleSpec(
        name="MAP",
        category="core",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=("LIST",),
        required_permission=None,
        description="Key-value map inspection, safe lookup, mutation, and merging.",
        functions=dict(
            [
                _f("LEN", 1, 1, "Returns number of entries in map."),
                _f("KEYS", 1, 1, "Returns list of keys."),
                _f("VALUES", 1, 1, "Returns list of values."),
                _f("ENTRIES", 1, 1, "Returns list of [key, value] pairs."),
                _f("HAS", 2, 2, "Returns TRUE if key exists."),
                _f("GET", 2, 3, "Returns value for key or optional default (NULL)."),
                _f("SET", 3, 3, "Sets key to value and returns map."),
                _f("DELETE", 2, 2, "Removes key and returns TRUE if it existed."),
                _f("MERGE", 2, 2, "Returns a new map merging a and b (b overrides)."),
                _f("CLEAR", 1, 1, "Removes all entries from map and returns map."),
            ]
        ),
    ),
    "TYPE": StdlibModuleSpec(
        name="TYPE",
        category="core",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=(),
        required_permission=None,
        description="Runtime type inspection and strict type assertion helpers.",
        functions=dict(
            [
                _f("OF", 1, 1, "Returns canonical DPL type name string."),
                _f("IS_NUMBER", 1, 1, "Returns TRUE if value is NUMBER."),
                _f("IS_STRING", 1, 1, "Returns TRUE if value is STRING."),
                _f("IS_BOOLEAN", 1, 1, "Returns TRUE if value is BOOLEAN."),
                _f("IS_NULL", 1, 1, "Returns TRUE if value is NULL."),
                _f("IS_LIST", 1, 1, "Returns TRUE if value is LIST."),
                _f("IS_MAP", 1, 1, "Returns TRUE if value is MAP (not ERROR)."),
                _f("IS_ERROR", 1, 1, "Returns TRUE if value is a structured ERROR."),
                _f("CHECK", 2, 2, "Asserts value has expected type name; returns value or raises error."),
            ]
        ),
    ),
    "ERROR": StdlibModuleSpec(
        name="ERROR",
        category="core",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=("TYPE",),
        required_permission=None,
        description="Structured error values, assertions, and explicit exception raising.",
        functions=dict(
            [
                _f("NEW", 2, 2, "Creates a structured ERROR object with code and message."),
                _f("IS_ERROR", 1, 1, "Returns TRUE if value is a structured ERROR."),
                _f("CODE", 1, 1, "Returns the error code string of an ERROR object."),
                _f("MESSAGE", 1, 1, "Returns the message string of an ERROR object."),
                _f("THROW", 2, 2, "Raises a structured runtime error with line number."),
                _f("ASSERT", 2, 2, "Raises [ASSERTION_FAILED] if condition is falsy."),
            ]
        ),
    ),
    # --- ADVANCED MODULES ---
    "FILE": StdlibModuleSpec(
        name="FILE",
        category="advanced",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=("ERROR",),
        required_permission="file",
        description="Capability-based virtual workspace file I/O (zero host disk access).",
        functions=dict(
            [
                _f("READ", 1, 1, "Reads text from a virtual sandbox file."),
                _f("WRITE", 2, 2, "Writes text to a virtual sandbox file; returns char count."),
                _f("APPEND", 2, 2, "Appends text to a virtual sandbox file; returns new char count."),
                _f("EXISTS", 1, 1, "Returns TRUE if virtual file exists."),
                _f("DELETE", 1, 1, "Deletes virtual file; returns TRUE if deleted."),
                _f("LIST", 0, 1, "Lists virtual files (optionally under relative prefix)."),
                _f("SIZE", 1, 1, "Returns character size of virtual file."),
            ]
        ),
    ),
    "JSON": StdlibModuleSpec(
        name="JSON",
        category="advanced",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=("STRING", "MAP", "LIST"),
        required_permission=None,
        description="Safe, depth-bounded JSON parsing and serialization.",
        functions=dict(
            [
                _f("PARSE", 1, 1, "Parses a JSON string into DPL values."),
                _f("STRINGIFY", 1, 2, "Serializes a DPL value to JSON (optional pretty boolean)."),
                _f("IS_VALID", 1, 1, "Returns TRUE if string is valid JSON."),
            ]
        ),
    ),
    "DATE": StdlibModuleSpec(
        name="DATE",
        category="advanced",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=("NUMBER", "STRING"),
        required_permission=None,
        description="ISO-8601 calendar date construction and arithmetic (UTC).",
        functions=dict(
            [
                _f("TODAY", 0, 0, "Returns current UTC date as YYYY-MM-DD."),
                _f("FROM_PARTS", 3, 3, "Constructs YYYY-MM-DD from (year, month, day)."),
                _f("YEAR", 1, 1, "Extracts integer year from YYYY-MM-DD."),
                _f("MONTH", 1, 1, "Extracts integer month (1-12) from YYYY-MM-DD."),
                _f("DAY", 1, 1, "Extracts integer day (1-31) from YYYY-MM-DD."),
                _f("WEEKDAY", 1, 1, "Returns weekday name (Monday..Sunday) for YYYY-MM-DD."),
                _f("ADD_DAYS", 2, 2, "Adds integer days to YYYY-MM-DD."),
                _f("DIFF_DAYS", 2, 2, "Returns integer days between isoA and isoB (isoA - isoB)."),
                _f("IS_LEAP", 1, 1, "Returns TRUE if year is a leap year."),
            ]
        ),
    ),
    "TIME": StdlibModuleSpec(
        name="TIME",
        category="advanced",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=("NUMBER", "DATE"),
        required_permission=None,
        description="UTC timestamps, millisecond arithmetic, and ISO-8601 formatting.",
        functions=dict(
            [
                _f("NOW_ISO", 0, 0, "Returns current UTC timestamp in ISO-8601 format."),
                _f("NOW_MS", 0, 0, "Returns current Unix epoch time in milliseconds."),
                _f("FORMAT_MS", 1, 1, "Formats epoch milliseconds to UTC ISO-8601 string."),
                _f("FROM_SECONDS", 1, 1, "Converts seconds to milliseconds."),
                _f("DIFF_MS", 2, 2, "Returns difference (a - b) in milliseconds."),
                _f("PARSE_ISO", 1, 1, "Parses ISO-8601 timestamp string to epoch milliseconds."),
            ]
        ),
    ),
    "RANDOM": StdlibModuleSpec(
        name="RANDOM",
        category="advanced",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=("NUMBER", "LIST"),
        required_permission=None,
        description="Isolated per-execution pseudorandom number generator.",
        functions=dict(
            [
                _f("SEED", 1, 1, "Seeds the isolated runtime PRNG for deterministic output."),
                _f("FLOAT", 0, 0, "Returns random float in [0.0, 1.0)."),
                _f("INT", 2, 2, "Returns random integer in [min, max] inclusive."),
                _f("BOOL", 0, 0, "Returns random TRUE or FALSE."),
                _f("CHOICE", 1, 1, "Returns a random element from a non-empty list."),
                _f("SHUFFLE", 1, 1, "Returns a new shuffled copy of a list."),
            ]
        ),
    ),
    "MODULE": StdlibModuleSpec(
        name="MODULE",
        category="advanced",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=("LIST", "MAP"),
        required_permission=None,
        description="Runtime standard library introspection, dependency graph, and permissions.",
        functions=dict(
            [
                _f("LIST", 0, 0, "Returns sorted list of all available stdlib module names."),
                _f("IMPORTED", 0, 0, "Returns sorted list of modules imported by this program."),
                _f("INFO", 1, 1, "Returns metadata map for a standard library module."),
                _f("HAS", 1, 1, "Returns TRUE if standard library module exists."),
                _f("VERSION", 0, 0, "Returns the DPL standard library version string."),
                _f("DEPS", 1, 1, "Returns resolved transitive dependency list for a module."),
                _f("PERMISSIONS", 0, 0, "Returns sorted list of granted runtime permissions."),
            ]
        ),
    ),
    "HTTP": StdlibModuleSpec(
        name="HTTP",
        category="advanced",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=("ERROR", "STRING", "MAP"),
        required_permission="http",
        description="Restricted server-side HTTP adapter (HTTPS only, SSRF-blocked, permission-gated).",
        functions=dict(
            [
                _f("GET", 1, 1, "Performs a restricted HTTPS GET via server adapter."),
                _f("POST", 2, 2, "Performs a restricted HTTPS POST via server adapter."),
                _f("IS_ALLOWED_URL", 1, 1, "Returns TRUE if URL passes HTTPS and SSRF checks."),
                _f("ENCODE_QUERY", 1, 1, "Encodes a flat MAP into a URL query string."),
            ]
        ),
    ),
    "AI": StdlibModuleSpec(
        name="AI",
        category="advanced",
        version=STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=("STRING", "ERROR"),
        required_permission="ai",
        description="Server-mediated AI capability library (Phase 3).",
        functions={
            full_name.split(".", 1)[1]: StdlibFuncSpec(
                name=full_name.split(".", 1)[1],
                min_args=lo,
                max_args=hi,
                description=desc,
            )
            for full_name, (lo, hi, desc) in AI_OPERATIONS.items()
        },
    ),
    "DB": StdlibModuleSpec(
        name="DB",
        category="advanced",
        version=DB_STDLIB_VERSION,
        min_dpl_version="1.0",
        dependencies=("ERROR", "LIST", "MAP"),
        required_permission="db",
        description="Permission-gated parameterized database engine (SQLite, optional PostgreSQL/MySQL adapters).",
        functions={
            op_name: StdlibFuncSpec(
                name=op_name,
                min_args=lo,
                max_args=hi,
                description=desc,
            )
            for op_name, (lo, hi, desc) in DB_OPERATIONS.items()
        },
    ),
}

ALL_STDLIB_MODULES: FrozenSet[str] = frozenset(STDLIB_MODULES_SPEC.keys())


def resolve_module_dependencies(module_name: str, dpl_version: str = "1.0") -> Tuple[List[str], Optional[str]]:
    """Topologically resolve transitive dependencies and validate version compatibility.

    Returns (ordered_deps, error_message).
    """
    spec = STDLIB_MODULES_SPEC.get(module_name)
    if spec is None:
        return [], f"Unknown standard library module '{module_name}'."

    if _parse_version_tuple(dpl_version) < _parse_version_tuple(spec.min_dpl_version):
        return [], (
            f"Module '{module_name}' requires DPL {spec.min_dpl_version} or higher "
            f"(program declares {dpl_version})."
        )

    visited: Set[str] = set()
    active: Set[str] = set()
    order: List[str] = []

    def _visit(name: str) -> Optional[str]:
        if name in active:
            return f"Circular standard library dependency detected involving '{name}'."
        if name in visited:
            return None
        mod = STDLIB_MODULES_SPEC.get(name)
        if mod is None:
            return f"Missing dependency module '{name}'."
        if _parse_version_tuple(dpl_version) < _parse_version_tuple(mod.min_dpl_version):
            return f"Dependency '{name}' requires DPL {mod.min_dpl_version}."
        active.add(name)
        for dep in mod.dependencies:
            err = _visit(dep)
            if err:
                return err
        active.remove(name)
        visited.add(name)
        if name != module_name:
            order.append(name)
        return None

    err = _visit(module_name)
    if err:
        return [], err
    return order, None


class StdlibRuntime:
    """Stateful, isolated per-execution standard library dispatcher shared by AST & VM."""

    def __init__(
        self,
        imported_modules: Optional[Set[str]] = None,
        permissions: Optional[Set[str]] = None,
        vfs: Optional[VirtualFileSystem] = None,
        http_handler: Optional[HTTPHandler] = None,
        db_manager: Optional[DatabaseManager] = None,
        max_string_len: int = MAX_STDLIB_STRING_LEN,
        max_collection_items: int = MAX_STDLIB_COLLECTION_ITEMS,
    ) -> None:
        self.imported_modules: Set[str] = set(imported_modules) if imported_modules else set()
        self.permissions: Set[str] = set(permissions) if permissions else set()
        self.vfs = vfs if vfs is not None else VirtualFileSystem()
        self._http_handler = http_handler
        self._db_manager = db_manager
        self.http_calls_made = 0
        self.max_string_len = max_string_len
        self.max_collection_items = max_collection_items
        self._rng = random.Random()

    def _require_permission(self, perm: str, callee: str, line: int, col: int) -> None:
        if perm not in self.permissions:
            raise DPLRuntimeError(
                f"[PERMISSION_DENIED] {callee}() requires explicit '{perm}' capability permission.",
                line=line,
                column=col,
                hint=f"Grant '{perm}' in execution permissions to use {callee.split('.')[0]} operations.",
            )

    @staticmethod
    def _req_str(val: Any, callee: str, line: int, col: int, label: str = "argument") -> str:
        if not isinstance(val, str):
            raise DPLRuntimeError(f"{callee}() expects STRING {label}, got {_dpl_type(val)}.", line=line, column=col)
        return val

    @staticmethod
    def _req_num(val: Any, callee: str, line: int, col: int, label: str = "argument") -> float | int:
        if not _is_num(val):
            raise DPLRuntimeError(f"{callee}() expects NUMBER {label}, got {_dpl_type(val)}.", line=line, column=col)
        return val

    @staticmethod
    def _req_int(val: Any, callee: str, line: int, col: int, label: str = "argument") -> int:
        if not _is_num(val) or (isinstance(val, float) and not val.is_integer()):
            raise DPLRuntimeError(f"{callee}() expects integer NUMBER {label}, got {_dpl_type(val)}.", line=line, column=col)
        return int(val)

    @staticmethod
    def _req_list(val: Any, callee: str, line: int, col: int, label: str = "argument") -> List[Any]:
        if not isinstance(val, list):
            raise DPLRuntimeError(f"{callee}() expects LIST {label}, got {_dpl_type(val)}.", line=line, column=col)
        return val

    @staticmethod
    def _req_map(val: Any, callee: str, line: int, col: int, label: str = "argument") -> Dict[str, Any]:
        if not isinstance(val, dict):
            raise DPLRuntimeError(f"{callee}() expects MAP {label}, got {_dpl_type(val)}.", line=line, column=col)
        return val

    def _check_str_len(self, text: str, callee: str, line: int, col: int) -> str:
        if len(text) > self.max_string_len:
            raise DPLRuntimeError(
                f"{callee}() result exceeds maximum string length ({self.max_string_len:,}).",
                line=line,
                column=col,
            )
        return text

    @staticmethod
    def _parse_iso_date(raw: Any, callee: str, line: int, col: int) -> date:
        if not isinstance(raw, str):
            raise DPLRuntimeError(f"{callee}() expects ISO date STRING (YYYY-MM-DD).", line=line, column=col)
        try:
            return date.fromisoformat(raw.strip())
        except ValueError:
            raise DPLRuntimeError(f"{callee}() invalid ISO date {raw!r}; expected YYYY-MM-DD.", line=line, column=col)

    def invoke(self, callee: str, args: List[Any], line: int = 1, column: int = 1) -> Any:
        if "." not in callee:
            raise DPLRuntimeError(f"Unknown stdlib call '{callee}'.", line=line, column=column)
        mod_name, fn_name = callee.split(".", 1)
        mod = STDLIB_MODULES_SPEC.get(mod_name)
        if mod is None:
            raise DPLRuntimeError(f"Unknown module '{mod_name}'.", line=line, column=column)
        spec = mod.functions.get(fn_name)
        if spec is None:
            raise DPLRuntimeError(f"Unknown function '{callee}'.", line=line, column=column)
        if len(args) < spec.min_args or len(args) > spec.max_args:
            expected = f"{spec.min_args}" if spec.min_args == spec.max_args else f"{spec.min_args}..{spec.max_args}"
            raise DPLRuntimeError(
                f"{callee}() expects {expected} argument(s), got {len(args)}.",
                line=line,
                column=column,
            )

        # Dispatch by module
        if mod_name == "STRING":
            return self._exec_string(fn_name, callee, args, line, column)
        if mod_name == "NUMBER":
            return self._exec_number(fn_name, callee, args, line, column)
        if mod_name == "BOOLEAN":
            return self._exec_boolean(fn_name, callee, args, line, column)
        if mod_name == "MATH":
            return self._exec_math(fn_name, callee, args, line, column)
        if mod_name == "ARRAY":
            return self._exec_array(fn_name, callee, args, line, column)
        if mod_name == "LIST":
            return self._exec_list(fn_name, callee, args, line, column)
        if mod_name == "MAP":
            return self._exec_map(fn_name, callee, args, line, column)
        if mod_name == "TYPE":
            return self._exec_type(fn_name, callee, args, line, column)
        if mod_name == "ERROR":
            return self._exec_error(fn_name, callee, args, line, column)
        if mod_name == "FILE":
            return self._exec_file(fn_name, callee, args, line, column)
        if mod_name == "JSON":
            return self._exec_json(fn_name, callee, args, line, column)
        if mod_name == "DATE":
            return self._exec_date(fn_name, callee, args, line, column)
        if mod_name == "TIME":
            return self._exec_time(fn_name, callee, args, line, column)
        if mod_name == "RANDOM":
            return self._exec_random(fn_name, callee, args, line, column)
        if mod_name == "MODULE":
            return self._exec_module(fn_name, callee, args, line, column)
        if mod_name == "HTTP":
            return self._exec_http(fn_name, callee, args, line, column)
        if mod_name == "DB":
            return self._exec_db(fn_name, callee, args, line, column)
        raise DPLRuntimeError(f"Unsupported module '{mod_name}'.", line=line, column=column)

    # --- CORE IMPLEMENTATIONS ---

    def _exec_string(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        if fn == "UPPER":
            return self._req_str(args[0], callee, line, col).upper()
        if fn == "LOWER":
            return self._req_str(args[0], callee, line, col).lower()
        if fn == "TRIM":
            return self._req_str(args[0], callee, line, col).strip()
        if fn == "CONTAINS":
            return self._req_str(args[1], callee, line, col) in self._req_str(args[0], callee, line, col)
        if fn == "STARTS_WITH":
            return self._req_str(args[0], callee, line, col).startswith(self._req_str(args[1], callee, line, col))
        if fn == "ENDS_WITH":
            return self._req_str(args[0], callee, line, col).endswith(self._req_str(args[1], callee, line, col))
        if fn == "REPLACE":
            s = self._req_str(args[0], callee, line, col)
            old = self._req_str(args[1], callee, line, col)
            new = self._req_str(args[2], callee, line, col)
            return self._check_str_len(s.replace(old, new), callee, line, col)
        if fn == "SPLIT":
            s = self._req_str(args[0], callee, line, col)
            sep = self._req_str(args[1], callee, line, col)
            return s.split(sep) if sep != "" else list(s)
        if fn == "JOIN":
            xs = self._req_list(args[0], callee, line, col)
            sep = self._req_str(args[1], callee, line, col)
            return self._check_str_len(sep.join(_fmt(v) for v in xs), callee, line, col)
        if fn == "SUBSTR":
            s = self._req_str(args[0], callee, line, col)
            start = max(0, self._req_int(args[1], callee, line, col, "start"))
            end = max(0, self._req_int(args[2], callee, line, col, "end"))
            return s[start:end]
        if fn == "LEN":
            return len(self._req_str(args[0], callee, line, col))
        if fn == "REPEAT":
            s = self._req_str(args[0], callee, line, col)
            cnt = self._req_int(args[1], callee, line, col, "count")
            if cnt < 0:
                raise DPLRuntimeError("STRING.REPEAT() count cannot be negative.", line=line, column=col)
            if len(s) * cnt > self.max_string_len:
                raise DPLRuntimeError(
                    f"STRING.REPEAT() result exceeds maximum string length ({self.max_string_len:,}).",
                    line=line,
                    column=col,
                )
            return s * cnt
        if fn == "REVERSE":
            return self._req_str(args[0], callee, line, col)[::-1]
        if fn == "INDEX_OF":
            return self._req_str(args[0], callee, line, col).find(self._req_str(args[1], callee, line, col))
        raise DPLRuntimeError(f"Unknown function '{callee}'.", line=line, column=col)

    def _exec_number(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        if fn == "PARSE":
            v = args[0]
            if _is_num(v):
                return v
            if isinstance(v, bool):
                return 1 if v else 0
            if isinstance(v, str):
                s = v.strip()
                try:
                    num: float | int = float(s) if ("." in s or "e" in s.lower()) else int(s)
                    if isinstance(num, float) and not math.isfinite(num):
                        raise ValueError("non-finite")
                    return num
                except ValueError:
                    raise DPLRuntimeError(f"NUMBER.PARSE() invalid numeric string {v!r}.", line=line, column=col)
            raise DPLRuntimeError(f"NUMBER.PARSE() cannot convert {_dpl_type(v)}.", line=line, column=col)
        if fn == "IS_INT":
            v = args[0]
            return _is_num(v) and (isinstance(v, int) or (math.isfinite(v) and v.is_integer()))
        if fn == "IS_FLOAT":
            v = args[0]
            return isinstance(v, float) and math.isfinite(v) and not v.is_integer()
        if fn == "IS_EVEN":
            return self._req_int(args[0], callee, line, col) % 2 == 0
        if fn == "IS_ODD":
            return self._req_int(args[0], callee, line, col) % 2 != 0
        if fn == "IS_FINITE":
            v = args[0]
            return _is_num(v) and math.isfinite(v)
        if fn == "CLAMP":
            n = self._req_num(args[0], callee, line, col, "value")
            lo = self._req_num(args[1], callee, line, col, "min")
            hi = self._req_num(args[2], callee, line, col, "max")
            if lo > hi:
                raise DPLRuntimeError("NUMBER.CLAMP() requires min <= max.", line=line, column=col)
            return max(lo, min(n, hi))
        if fn == "TO_INT":
            return int(self._req_num(args[0], callee, line, col))
        if fn == "TO_FLOAT":
            return float(self._req_num(args[0], callee, line, col))
        if fn == "TO_FIXED":
            n = self._req_num(args[0], callee, line, col, "value")
            digits = self._req_int(args[1], callee, line, col, "digits")
            if digits < 0 or digits > 12:
                raise DPLRuntimeError("NUMBER.TO_FIXED() digits must be between 0 and 12.", line=line, column=col)
            return f"{float(n):.{digits}f}"
        raise DPLRuntimeError(f"Unknown function '{callee}'.", line=line, column=col)

    def _exec_boolean(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        if fn == "PARSE":
            v = args[0]
            if isinstance(v, bool):
                return v
            if isinstance(v, str):
                low = v.strip().lower()
                if low in ("true", "1", "yes"):
                    return True
                if low in ("false", "0", "no"):
                    return False
            raise DPLRuntimeError(f"BOOLEAN.PARSE() cannot parse {v!r} as BOOLEAN.", line=line, column=col)
        if fn == "TO_BOOL":
            return _truthy(args[0])
        if fn == "AND":
            return _truthy(args[0]) and _truthy(args[1])
        if fn == "OR":
            return _truthy(args[0]) or _truthy(args[1])
        if fn == "NOT":
            return not _truthy(args[0])
        if fn == "XOR":
            return _truthy(args[0]) != _truthy(args[1])
        if fn == "TO_INT":
            if not isinstance(args[0], bool):
                raise DPLRuntimeError(f"BOOLEAN.TO_INT() expects BOOLEAN, got {_dpl_type(args[0])}.", line=line, column=col)
            return 1 if args[0] else 0
        raise DPLRuntimeError(f"Unknown function '{callee}'.", line=line, column=col)

    def _exec_math(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        if fn == "PI":
            return math.pi
        if fn == "E":
            return math.e
        if fn == "ABS":
            return abs(self._req_num(args[0], callee, line, col))
        if fn == "MIN":
            return min(self._req_num(args[0], callee, line, col), self._req_num(args[1], callee, line, col))
        if fn == "MAX":
            return max(self._req_num(args[0], callee, line, col), self._req_num(args[1], callee, line, col))
        if fn == "FLOOR":
            return math.floor(self._req_num(args[0], callee, line, col))
        if fn == "CEIL":
            return math.ceil(self._req_num(args[0], callee, line, col))
        if fn == "ROUND":
            n = self._req_num(args[0], callee, line, col)
            if len(args) == 2:
                return round(n, self._req_int(args[1], callee, line, col, "digits"))
            return round(n)
        if fn == "SQRT":
            n = self._req_num(args[0], callee, line, col)
            if n < 0:
                raise DPLRuntimeError("MATH.SQRT() domain error: negative number.", line=line, column=col)
            res = math.sqrt(n)
            return int(res) if res.is_integer() else res
        if fn == "POW":
            base = self._req_num(args[0], callee, line, col, "base")
            exp = self._req_num(args[1], callee, line, col, "exp")
            if abs(exp) > 1000:
                raise DPLRuntimeError("MATH.POW() exponent exceeds safe sandbox bound (|exp| <= 1000).", line=line, column=col)
            try:
                res = math.pow(base, exp)
            except (OverflowError, ValueError) as exc:
                raise DPLRuntimeError(f"MATH.POW() error: {exc}.", line=line, column=col)
            return int(res) if res.is_integer() and abs(res) < 1e15 else res
        if fn == "SIN":
            return math.sin(self._req_num(args[0], callee, line, col))
        if fn == "COS":
            return math.cos(self._req_num(args[0], callee, line, col))
        if fn == "TAN":
            return math.tan(self._req_num(args[0], callee, line, col))
        if fn == "LOG":
            n = self._req_num(args[0], callee, line, col)
            if n <= 0:
                raise DPLRuntimeError("MATH.LOG() domain error: argument must be positive.", line=line, column=col)
            return math.log(n)
        if fn == "SIGN":
            n = self._req_num(args[0], callee, line, col)
            return 1 if n > 0 else (-1 if n < 0 else 0)
        if fn == "GCD":
            a = self._req_int(args[0], callee, line, col, "first")
            b = self._req_int(args[1], callee, line, col, "second")
            return math.gcd(a, b)
        raise DPLRuntimeError(f"Unknown function '{callee}'.", line=line, column=col)

    def _exec_array(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        if fn == "NEW":
            size = self._req_int(args[0], callee, line, col, "size")
            if size < 0:
                raise DPLRuntimeError("ARRAY.NEW() size cannot be negative.", line=line, column=col)
            if size > self.max_collection_items:
                raise DPLRuntimeError(f"ARRAY.NEW() size exceeds limit ({self.max_collection_items:,}).", line=line, column=col)
            fill = args[1] if len(args) == 2 else None
            return [fill for _ in range(size)]
        if fn == "LEN":
            return len(self._req_list(args[0], callee, line, col))
        if fn == "GET":
            arr = self._req_list(args[0], callee, line, col)
            idx = self._req_int(args[1], callee, line, col, "index")
            if idx < 0 or idx >= len(arr):
                raise DPLRuntimeError(f"ARRAY.GET() index {idx} out of bounds (len {len(arr)}).", line=line, column=col)
            return arr[idx]
        if fn == "SET":
            arr = self._req_list(args[0], callee, line, col)
            idx = self._req_int(args[1], callee, line, col, "index")
            if idx < 0 or idx >= len(arr):
                raise DPLRuntimeError(f"ARRAY.SET() index {idx} out of bounds (len {len(arr)}).", line=line, column=col)
            arr[idx] = args[2]
            return arr
        if fn == "SLICE":
            arr = self._req_list(args[0], callee, line, col)
            start = max(0, self._req_int(args[1], callee, line, col, "start"))
            end = max(0, self._req_int(args[2], callee, line, col, "end"))
            return arr[start:end]
        if fn == "CONCAT":
            a = self._req_list(args[0], callee, line, col)
            b = self._req_list(args[1], callee, line, col)
            if len(a) + len(b) > self.max_collection_items:
                raise DPLRuntimeError("ARRAY.CONCAT() exceeds collection size limit.", line=line, column=col)
            return [*a, *b]
        if fn == "CONTAINS":
            arr = self._req_list(args[0], callee, line, col)
            target = args[1]
            return any(self._strict_eq(el, target) for el in arr)
        if fn == "INDEX_OF":
            arr = self._req_list(args[0], callee, line, col)
            target = args[1]
            for i, el in enumerate(arr):
                if self._strict_eq(el, target):
                    return i
            return -1
        if fn == "FILL":
            arr = self._req_list(args[0], callee, line, col)
            for i in range(len(arr)):
                arr[i] = args[1]
            return arr
        raise DPLRuntimeError(f"Unknown function '{callee}'.", line=line, column=col)

    @staticmethod
    def _strict_eq(a: Any, b: Any) -> bool:
        if _is_num(a) and _is_num(b):
            return a == b
        return type(a) is type(b) and a == b

    def _exec_list(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        if fn == "LEN":
            return len(self._req_list(args[0], callee, line, col))
        if fn == "PUSH":
            xs = self._req_list(args[0], callee, line, col)
            if len(xs) >= self.max_collection_items:
                raise DPLRuntimeError("LIST.PUSH() exceeds collection size limit.", line=line, column=col)
            xs.append(args[1])
            return len(xs)
        if fn == "POP":
            xs = self._req_list(args[0], callee, line, col)
            if not xs:
                raise DPLRuntimeError("LIST.POP() called on an empty LIST.", line=line, column=col)
            return xs.pop()
        if fn == "FIRST":
            xs = self._req_list(args[0], callee, line, col)
            return xs[0] if xs else None
        if fn == "LAST":
            xs = self._req_list(args[0], callee, line, col)
            return xs[-1] if xs else None
        if fn == "REVERSE":
            return list(reversed(self._req_list(args[0], callee, line, col)))
        if fn == "SORT":
            xs = self._req_list(args[0], callee, line, col)
            if not xs:
                return []
            if all(_is_num(v) for v in xs) or all(isinstance(v, str) for v in xs):
                return sorted(xs)
            raise DPLRuntimeError("LIST.SORT() requires all NUMBER or all STRING elements.", line=line, column=col)
        if fn == "SLICE":
            xs = self._req_list(args[0], callee, line, col)
            s = max(0, self._req_int(args[1], callee, line, col, "start"))
            e = max(0, self._req_int(args[2], callee, line, col, "end"))
            return xs[s:e]
        if fn == "CONTAINS":
            xs = self._req_list(args[0], callee, line, col)
            return any(self._strict_eq(el, args[1]) for el in xs)
        if fn == "INDEX_OF":
            xs = self._req_list(args[0], callee, line, col)
            for i, el in enumerate(xs):
                if self._strict_eq(el, args[1]):
                    return i
            return -1
        if fn == "REMOVE_AT":
            xs = self._req_list(args[0], callee, line, col)
            idx = self._req_int(args[1], callee, line, col, "index")
            if idx < 0 or idx >= len(xs):
                raise DPLRuntimeError(f"LIST.REMOVE_AT() index {idx} out of bounds.", line=line, column=col)
            return xs.pop(idx)
        if fn == "RANGE":
            start = self._req_int(args[0], callee, line, col, "start")
            end = self._req_int(args[1], callee, line, col, "end")
            step = self._req_int(args[2], callee, line, col, "step") if len(args) == 3 else 1
            if step == 0:
                raise DPLRuntimeError("LIST.RANGE() step cannot be 0.", line=line, column=col)
            r = range(start, end, step)
            if len(r) > self.max_collection_items:
                raise DPLRuntimeError(f"LIST.RANGE() size exceeds limit ({self.max_collection_items:,}).", line=line, column=col)
            return list(r)
        if fn == "SUM":
            xs = self._req_list(args[0], callee, line, col)
            total: float | int = 0
            for el in xs:
                if not _is_num(el):
                    raise DPLRuntimeError(f"LIST.SUM() requires NUMBER elements, got {_dpl_type(el)}.", line=line, column=col)
                total += el
            return total
        if fn == "UNIQUE":
            xs = self._req_list(args[0], callee, line, col)
            out: List[Any] = []
            for el in xs:
                if not any(self._strict_eq(existing, el) for existing in out):
                    out.append(el)
            return out
        if fn == "FLATTEN":
            xs = self._req_list(args[0], callee, line, col)
            out_f: List[Any] = []
            for el in xs:
                if isinstance(el, list):
                    out_f.extend(el)
                else:
                    out_f.append(el)
                if len(out_f) > self.max_collection_items:
                    raise DPLRuntimeError("LIST.FLATTEN() exceeds collection size limit.", line=line, column=col)
            return out_f
        raise DPLRuntimeError(f"Unknown function '{callee}'.", line=line, column=col)

    def _exec_map(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        m = self._req_map(args[0], callee, line, col)
        if fn == "LEN":
            return len(m)
        if fn == "KEYS":
            return list(m.keys())
        if fn == "VALUES":
            return list(m.values())
        if fn == "ENTRIES":
            return [[k, v] for k, v in m.items()]
        if fn == "HAS":
            return _fmt(args[1]) in m
        if fn == "GET":
            default = args[2] if len(args) == 3 else None
            return m.get(_fmt(args[1]), default)
        if fn == "SET":
            key = _fmt(args[1])
            if key not in m and len(m) >= self.max_collection_items:
                raise DPLRuntimeError("MAP.SET() exceeds collection size limit.", line=line, column=col)
            m[key] = args[2]
            return m
        if fn == "DELETE":
            key = _fmt(args[1])
            if key in m:
                del m[key]
                return True
            return False
        if fn == "MERGE":
            other = self._req_map(args[1], callee, line, col, "second map")
            merged = {**m, **other}
            if len(merged) > self.max_collection_items:
                raise DPLRuntimeError("MAP.MERGE() exceeds collection size limit.", line=line, column=col)
            return merged
        if fn == "CLEAR":
            m.clear()
            return m
        raise DPLRuntimeError(f"Unknown function '{callee}'.", line=line, column=col)

    def _exec_type(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        v = args[0]
        if fn == "OF":
            return _dpl_type(v)
        if fn == "IS_NUMBER":
            return _is_num(v)
        if fn == "IS_STRING":
            return isinstance(v, str)
        if fn == "IS_BOOLEAN":
            return isinstance(v, bool)
        if fn == "IS_NULL":
            return v is None
        if fn == "IS_LIST":
            return isinstance(v, list)
        if fn == "IS_MAP":
            return isinstance(v, dict) and not _is_error_obj(v)
        if fn == "IS_ERROR":
            return _is_error_obj(v)
        if fn == "CHECK":
            expected = self._req_str(args[1], callee, line, col, "expectedType").strip().upper()
            actual = _dpl_type(v)
            if actual != expected:
                raise DPLRuntimeError(
                    f"[TYPE_ERROR] Expected {expected}, got {actual}.",
                    line=line,
                    column=col,
                )
            return v
        raise DPLRuntimeError(f"Unknown function '{callee}'.", line=line, column=col)

    def _exec_error(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        if fn == "NEW":
            code = self._req_str(args[0], callee, line, col, "code").strip() or "ERROR"
            msg = self._req_str(args[1], callee, line, col, "message")
            return {"__error__": True, "type": "ERROR", "code": code, "message": msg}
        if fn == "IS_ERROR":
            return _is_error_obj(args[0])
        if fn == "CODE":
            if not _is_error_obj(args[0]):
                raise DPLRuntimeError(f"ERROR.CODE() expects ERROR, got {_dpl_type(args[0])}.", line=line, column=col)
            return args[0]["code"]
        if fn == "MESSAGE":
            if not _is_error_obj(args[0]):
                raise DPLRuntimeError(f"ERROR.MESSAGE() expects ERROR, got {_dpl_type(args[0])}.", line=line, column=col)
            return args[0]["message"]
        if fn == "THROW":
            code = self._req_str(args[0], callee, line, col, "code").strip() or "ERROR"
            msg = self._req_str(args[1], callee, line, col, "message")
            raise DPLRuntimeError(f"[{code}] {msg}", line=line, column=col)
        if fn == "ASSERT":
            msg = self._req_str(args[1], callee, line, col, "message")
            if not _truthy(args[0]):
                raise DPLRuntimeError(f"[ASSERTION_FAILED] {msg}", line=line, column=col)
            return True
        raise DPLRuntimeError(f"Unknown function '{callee}'.", line=line, column=col)

    # --- ADVANCED IMPLEMENTATIONS ---

    def _exec_file(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        self._require_permission("file", callee, line, col)
        if fn == "READ":
            return self.vfs.read(args[0], line, col)
        if fn == "WRITE":
            content = self._req_str(args[1], callee, line, col, "content")
            return self.vfs.write(args[0], content, line, col)
        if fn == "APPEND":
            content = self._req_str(args[1], callee, line, col, "content")
            return self.vfs.append(args[0], content, line, col)
        if fn == "EXISTS":
            return self.vfs.exists(args[0], line, col)
        if fn == "DELETE":
            return self.vfs.delete(args[0], line, col)
        if fn == "LIST":
            prefix = self._req_str(args[0], callee, line, col, "prefix") if len(args) == 1 else None
            return self.vfs.list_files(prefix, line, col)
        if fn == "SIZE":
            return self.vfs.size(args[0], line, col)
        raise DPLRuntimeError(f"Unknown function '{callee}'.", line=line, column=col)

    def _exec_json(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        if fn == "PARSE":
            raw = self._req_str(args[0], callee, line, col)
            if len(raw) > self.max_string_len:
                raise DPLRuntimeError("JSON.PARSE() input exceeds maximum length.", line=line, column=col)
            try:
                parsed = json.loads(raw)
                _check_json_depth(parsed)
                return parsed
            except (json.JSONDecodeError, ValueError) as exc:
                raise DPLRuntimeError(f"[JSON_ERROR] {exc}", line=line, column=col)
        if fn == "STRINGIFY":
            pretty = bool(_truthy(args[1])) if len(args) == 2 else False
            try:
                _check_json_depth(args[0])
                out = (
                    json.dumps(args[0], ensure_ascii=False, indent=2)
                    if pretty
                    else json.dumps(args[0], ensure_ascii=False, separators=(",", ":"))
                )
            except (TypeError, ValueError) as exc:
                raise DPLRuntimeError(f"[JSON_ERROR] Cannot serialize value: {exc}", line=line, column=col)
            return self._check_str_len(out, callee, line, col)
        if fn == "IS_VALID":
            if not isinstance(args[0], str) or len(args[0]) > self.max_string_len:
                return False
            try:
                parsed = json.loads(args[0])
                _check_json_depth(parsed)
                return True
            except (json.JSONDecodeError, ValueError):
                return False
        raise DPLRuntimeError(f"Unknown function '{callee}'.", line=line, column=col)

    def _exec_date(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        if fn == "TODAY":
            return datetime.now(timezone.utc).date().isoformat()
        if fn == "FROM_PARTS":
            y = self._req_int(args[0], callee, line, col, "year")
            m = self._req_int(args[1], callee, line, col, "month")
            d = self._req_int(args[2], callee, line, col, "day")
            try:
                return date(y, m, d).isoformat()
            except ValueError as exc:
                raise DPLRuntimeError(f"DATE.FROM_PARTS() invalid date: {exc}.", line=line, column=col)
        if fn == "YEAR":
            return self._parse_iso_date(args[0], callee, line, col).year
        if fn == "MONTH":
            return self._parse_iso_date(args[0], callee, line, col).month
        if fn == "DAY":
            return self._parse_iso_date(args[0], callee, line, col).day
        if fn == "WEEKDAY":
            names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
            return names[self._parse_iso_date(args[0], callee, line, col).weekday()]
        if fn == "ADD_DAYS":
            base = self._parse_iso_date(args[0], callee, line, col)
            delta = self._req_int(args[1], callee, line, col, "days")
            try:
                return (base + timedelta(days=delta)).isoformat()
            except OverflowError:
                raise DPLRuntimeError("DATE.ADD_DAYS() result out of range.", line=line, column=col)
        if fn == "DIFF_DAYS":
            a = self._parse_iso_date(args[0], callee, line, col)
            b = self._parse_iso_date(args[1], callee, line, col)
            return (a - b).days
        if fn == "IS_LEAP":
            y = self._req_int(args[0], callee, line, col, "year")
            return (y % 4 == 0 and y % 100 != 0) or (y % 400 == 0)
        raise DPLRuntimeError(f"Unknown function '{callee}'.", line=line, column=col)

    def _exec_time(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        if fn == "NOW_ISO":
            return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if fn == "NOW_MS":
            return int(time.time() * 1000)
        if fn == "FORMAT_MS":
            ms = self._req_num(args[0], callee, line, col, "ms")
            try:
                dt = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
            except (OverflowError, OSError, ValueError):
                raise DPLRuntimeError("TIME.FORMAT_MS() timestamp out of range.", line=line, column=col)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        if fn == "FROM_SECONDS":
            return int(self._req_num(args[0], callee, line, col, "seconds") * 1000)
        if fn == "DIFF_MS":
            a = self._req_num(args[0], callee, line, col)
            b = self._req_num(args[1], callee, line, col)
            return a - b
        if fn == "PARSE_ISO":
            raw = self._req_str(args[0], callee, line, col).strip()
            normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
            try:
                dt = datetime.fromisoformat(normalized)
            except ValueError:
                raise DPLRuntimeError(f"TIME.PARSE_ISO() invalid ISO timestamp {raw!r}.", line=line, column=col)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp() * 1000)
        raise DPLRuntimeError(f"Unknown function '{callee}'.", line=line, column=col)

    def _exec_random(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        if fn == "SEED":
            seed_val = args[0]
            if not (_is_num(seed_val) or isinstance(seed_val, str)):
                raise DPLRuntimeError("RANDOM.SEED() expects a NUMBER or STRING seed.", line=line, column=col)
            self._rng.seed(seed_val)
            return True
        if fn == "FLOAT":
            return self._rng.random()
        if fn == "INT":
            lo = self._req_int(args[0], callee, line, col, "min")
            hi = self._req_int(args[1], callee, line, col, "max")
            if lo > hi:
                raise DPLRuntimeError("RANDOM.INT() requires min <= max.", line=line, column=col)
            return self._rng.randint(lo, hi)
        if fn == "BOOL":
            return self._rng.choice([True, False])
        if fn == "CHOICE":
            xs = self._req_list(args[0], callee, line, col)
            if not xs:
                raise DPLRuntimeError("RANDOM.CHOICE() cannot choose from an empty LIST.", line=line, column=col)
            return self._rng.choice(xs)
        if fn == "SHUFFLE":
            copy = list(self._req_list(args[0], callee, line, col))
            self._rng.shuffle(copy)
            return copy
        raise DPLRuntimeError(f"Unknown function '{callee}'.", line=line, column=col)

    def _exec_module(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        if fn == "LIST":
            return sorted(STDLIB_MODULES_SPEC.keys())
        if fn == "IMPORTED":
            return sorted(self.imported_modules)
        if fn == "HAS":
            name = self._req_str(args[0], callee, line, col).strip().upper()
            return name in STDLIB_MODULES_SPEC
        if fn == "VERSION":
            return STDLIB_VERSION
        if fn == "PERMISSIONS":
            return sorted(self.permissions)
        if fn == "DEPS":
            name = self._req_str(args[0], callee, line, col).strip().upper()
            deps, err = resolve_module_dependencies(name)
            if err:
                raise DPLRuntimeError(err, line=line, column=col)
            return deps
        if fn == "INFO":
            name = self._req_str(args[0], callee, line, col).strip().upper()
            spec = STDLIB_MODULES_SPEC.get(name)
            if spec is None:
                raise DPLRuntimeError(f"MODULE.INFO() unknown module '{name}'.", line=line, column=col)
            return {
                "name": spec.name,
                "category": spec.category,
                "version": spec.version,
                "minDplVersion": spec.min_dpl_version,
                "dependencies": list(spec.dependencies),
                "permission": spec.required_permission,
                "functions": sorted(spec.functions.keys()),
            }
        raise DPLRuntimeError(f"Unknown function '{callee}'.", line=line, column=col)

    def _exec_http(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        if fn == "IS_ALLOWED_URL":
            if not isinstance(args[0], str):
                return False
            ok, _ = validate_http_url(args[0])
            return ok
        if fn == "ENCODE_QUERY":
            m = self._req_map(args[0], callee, line, col)
            parts = [f"{quote_plus(str(k))}={quote_plus(_fmt(v))}" for k, v in m.items()]
            return self._check_str_len("&".join(parts), callee, line, col)

        self._require_permission("http", callee, line, col)
        url_raw = self._req_str(args[0], callee, line, col, "url")
        ok, url_or_reason = validate_http_url(url_raw)
        if not ok:
            raise DPLRuntimeError(f"[HTTP_BLOCKED] {url_or_reason}", line=line, column=col)

        body: Optional[str] = None
        if fn == "POST":
            body = self._req_str(args[1], callee, line, col, "body")
            if len(body) > MAX_HTTP_BODY_CHARS:
                raise DPLRuntimeError(
                    f"HTTP.POST() body exceeds maximum size ({MAX_HTTP_BODY_CHARS:,} chars).",
                    line=line,
                    column=col,
                )

        if self.http_calls_made >= MAX_HTTP_CALLS_PER_RUN:
            raise DPLRuntimeError(
                f"HTTP call limit ({MAX_HTTP_CALLS_PER_RUN} per run) exceeded.",
                line=line,
                column=col,
            )

        if self._http_handler is None:
            raise DPLRuntimeError(
                "[HTTP_NOT_CONFIGURED] Restricted server HTTP adapter is not configured for this run.",
                line=line,
                column=col,
                hint="Enable an explicit server-side HTTP adapter allowlist (DPL_HTTP_ALLOWED_HOSTS).",
            )

        self.http_calls_made += 1
        resp = self._http_handler(fn, url_or_reason, body)
        if not isinstance(resp, dict):
            raise DPLRuntimeError("HTTP adapter returned malformed response.", line=line, column=col)
        if not resp.get("ok"):
            code = str(resp.get("code") or "HTTP_ERROR")
            err = str(resp.get("error") or "HTTP request failed.")
            raise DPLRuntimeError(f"[{code}] {err}", line=line, column=col)
        text = str(resp.get("body") or "")[:MAX_HTTP_RESPONSE_CHARS]
        return {
            "status": int(resp.get("status", 200)),
            "body": text,
            "ok": 200 <= int(resp.get("status", 200)) < 300,
        }

    def _exec_db(self, fn: str, callee: str, args: List[Any], line: int, col: int) -> Any:
        self._require_permission("db", callee, line, col)
        mgr = self._db_manager if self._db_manager is not None else DatabaseManager()
        if fn == "CONNECTIONS":
            return mgr.list_connections()
        if fn == "STATUS":
            return mgr.status(line=line, column=col)
        if fn == "USE":
            alias = self._req_str(args[0], callee, line, col, "connection name")
            return mgr.use(alias, line=line, column=col)
        adapter = mgr.active(line=line, column=col)
        if fn == "QUERY":
            sql = self._req_str(args[0], callee, line, col, "SQL query")
            params = self._req_list(args[1], callee, line, col, "parameters") if len(args) == 2 else []
            return adapter.query(sql, params, line=line, column=col)
        if fn == "QUERY_ONE":
            sql = self._req_str(args[0], callee, line, col, "SQL query")
            params = self._req_list(args[1], callee, line, col, "parameters") if len(args) == 2 else []
            rows = adapter.query(sql, params, line=line, column=col)
            return rows[0] if rows else None
        if fn == "EXECUTE":
            sql = self._req_str(args[0], callee, line, col, "SQL statement")
            params = self._req_list(args[1], callee, line, col, "parameters") if len(args) == 2 else []
            return adapter.execute(sql, params, line=line, column=col)
        if fn == "BEGIN":
            adapter.begin(line=line, column=col)
            return True
        if fn == "COMMIT":
            adapter.commit(line=line, column=col)
            return True
        if fn == "ROLLBACK":
            adapter.rollback(line=line, column=col)
            return True
        if fn == "TABLES":
            return adapter.tables(line=line, column=col)
        if fn == "SCHEMA":
            table = self._req_str(args[0], callee, line, col, "table name")
            return adapter.table_info(table, line=line, column=col)
        raise DPLRuntimeError(f"Unknown DB function '{callee}'.", line=line, column=col)

