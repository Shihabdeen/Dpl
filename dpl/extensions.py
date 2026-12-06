"""Architecture Extension Interfaces for Dolphin Language (DPL) v1.0.0.

These abstract contracts define how compilation targets and standard libraries
plug into DPL's three-address Intermediate Representation (IR) without altering
the core language front-end (lexer, parser, semantic analyzer).

v1.0.0 Status:
  - WebBackend               -> Implemented (dpl/web_backend.py)
  - AndroidBackend           -> Implemented — project export (dpl/android_backend.py)
  - AILibraryInterface       -> Implemented (dpl/ai_stdlib.py + server/ai.ts)
  - DatabaseLibraryInterface -> Implemented (dpl/db_stdlib.py)
  - SelfHostingCompilerSpec  -> Implemented — Stage 3 (dpl/bootstrap.py + dpl/selfhost/)
  - HardwareLibraryInterface -> Abstract contract only (deferred to Phase 8)
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, List, Sequence

from .ir import IRInstruction


@dataclass(frozen=True)
class BuildArtifact:
    path: str
    content: str
    target: str


class CompilerBackend(ABC):
    """Base interface for translating DPL IR into a target platform output."""

    target_name: str
    status: str = "planned"

    @abstractmethod
    def emit(self, app_name: str, instructions: Sequence[IRInstruction]) -> List[BuildArtifact]:
        """Lower DPL IR instructions into one or more target source/binary files."""


class AndroidBackend(CompilerBackend):
    """Contract for lowering DPL IR into Kotlin / Jetpack Compose Android projects."""

    target_name = "android-kotlin"

    @abstractmethod
    def configure_manifest(self, package_id: str, permissions: Sequence[str]) -> str:
        """Return an AndroidManifest.xml template for the generated application."""


class WebBackend(CompilerBackend):
    """Contract for lowering DPL IR into ES2022 JavaScript or WebAssembly modules."""

    target_name = "web-es2022"

    @abstractmethod
    def emit_bundle_entry(self, app_name: str, mount_selector: str) -> str:
        """Generate the browser entry script binding DPL output to a DOM node."""


class AILibraryInterface(ABC):
    """Contract for future DPL standard-library AI module (`IMPORT AI`)."""

    @abstractmethod
    def generate_text(self, model: str, prompt: str) -> str:
        """Invoke a configured text generation provider via a server-side adapter."""

    @abstractmethod
    def analyze_document(self, mime_type: str, data: bytes, question: str) -> str:
        """Summarize or extract structured facts from an attached document."""


class DatabaseLibraryInterface(ABC):
    """Contract for future DPL parameterized database module (`IMPORT DB`)."""

    @abstractmethod
    def query(self, sql: str, params: Sequence[Any]) -> List[Dict[str, Any]]:
        """Execute a parameterized read query; never interpolate raw strings."""

    @abstractmethod
    def execute(self, sql: str, params: Sequence[Any]) -> int:
        """Execute a parameterized mutation query and return affected row count."""


class HardwareLibraryInterface(ABC):
    """Contract for future DPL embedded/hardware module (`IMPORT HW`)."""

    @abstractmethod
    def pin_mode(self, pin: int, mode: str) -> None:
        """Configure a GPIO pin as INPUT or OUTPUT."""

    @abstractmethod
    def digital_write(self, pin: int, high: bool) -> None:
        """Drive a digital GPIO pin high or low."""

    @abstractmethod
    def read_serial(self, port: str, max_bytes: int) -> bytes:
        """Read bounded bytes from a UART/serial device."""


class SelfHostingCompilerSpec(ABC):
    """Bootstrap contract for compiling the DPL compiler written in DPL itself.

    Planned bootstrap stages:
      - Stage 0 (current, v0.1): Python reference compiler & tree-walking interpreter.
      - Stage 1 (v0.3): Stack/register bytecode VM running DPL IR directly.
      - Stage 2 (v0.6): Lists, maps, structs, file/module imports in DPL.
      - Stage 3 (v1.0): Lexer, parser, semantic pass, and IR emitter rewritten in DPL.
    """

    @abstractmethod
    def bootstrap_stage(self) -> int:
        """Return the active bootstrap stage index (0..3)."""

    @abstractmethod
    def verify_fixpoint(self, stage_a_ir: str, stage_b_ir: str) -> bool:
        """Confirm self-compiled compiler output matches reference IR byte-for-byte."""
