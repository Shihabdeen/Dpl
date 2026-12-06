"""Concrete Kotlin / Jetpack Compose Android Backend for Dolphin Language (DPL) — Phase 6.

Implements `dpl.extensions.AndroidBackend`, translating verified DPL Three-Address
Intermediate Representation (IR) into a complete, exportable Android Studio project
using Kotlin 2.0, Jetpack Compose (Material 3), Navigation Compose, and Gradle Kotlin DSL.

Does NOT claim APK/AAB generation — outputs source and Gradle build files ready to open
and build in Android Studio (or via Gradle when an Android SDK is installed).

Security guarantees:
  - Strict Android applicationId / package ID validation (no reserved Java/Kotlin keywords).
  - Strict permission allowlist (`internet`, `camera`, `location`, `bluetooth`).
  - Safe XML escaping for AndroidManifest.xml and strings.xml.
  - Safe Kotlin literal escaping (including `$` to block string template injection).
  - Hardened manifest (`allowBackup="false"`, `usesCleartextTraffic="false"`).
  - Capability modules (Camera, GPS, Bluetooth) emitted only behind explicit permissions
    with Android runtime permission checks.
  - Firebase integration uses a placeholder `google-services.json.template` (gitignored
    real config) with zero hardcoded API keys.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from xml.sax.saxutils import escape as xml_escape

from .errors import DPLError, IRVerificationError
from .extensions import AndroidBackend, BuildArtifact
from .interpreter import (
    MAX_CALL_DEPTH,
    MAX_COLLECTION_ITEMS,
    MAX_LOOP_ITERATIONS,
    MAX_OUTPUT_LINES,
    MAX_STRING_LEN,
    MAX_TOTAL_OUTPUT_CHARS,
)
from .ir import IRGenerator, IRInstruction
from .lexer import Lexer
from .parser import Parser
from .semantic import SemanticAnalyzer
from .vm import (
    DEFAULT_VM_MAX_STEPS,
    IROpcode,
    IRVerifier,
    OperandKind,
    TypedInstruction,
    TypedOperand,
    VerifiedIRProgram,
    VMFunction,
)
from .web_backend import PRIVILEGED_SERVER_ONLY_MODULES, SUPPORTED_STDLIB_MODULES

ANDROID_BACKEND_VERSION = "0.6.0"

ALLOWED_ANDROID_PERMISSIONS: Tuple[str, ...] = (
    "internet",
    "camera",
    "location",
    "bluetooth",
)

PERMISSION_METADATA: Dict[str, Dict[str, Any]] = {
    "internet": {
        "label": "Internet",
        "description": "Allows HTTPS network access when explicitly used by app extensions.",
        "runtime": False,
        "manifestPermissions": ["android.permission.INTERNET"],
        "features": [],
    },
    "camera": {
        "label": "Camera",
        "description": "Enables Camera capability helper with explicit runtime permission request.",
        "runtime": True,
        "manifestPermissions": ["android.permission.CAMERA"],
        "features": [("android.hardware.camera", False)],
    },
    "location": {
        "label": "GPS / Location",
        "description": "Enables foreground GPS location helper with explicit runtime permission request.",
        "runtime": True,
        "manifestPermissions": [
            "android.permission.ACCESS_FINE_LOCATION",
            "android.permission.ACCESS_COARSE_LOCATION",
        ],
        "features": [("android.hardware.location.gps", False)],
    },
    "bluetooth": {
        "label": "Bluetooth",
        "description": "Enables Bluetooth adapter/scan helper with Android 12+ runtime permissions.",
        "runtime": True,
        "manifestPermissions": [
            "android.permission.BLUETOOTH_SCAN",
            "android.permission.BLUETOOTH_CONNECT",
        ],
        "legacyPermissions": [
            ("android.permission.BLUETOOTH", 30),
            ("android.permission.BLUETOOTH_ADMIN", 30),
        ],
        "features": [("android.hardware.bluetooth_le", False)],
    },
}

_PACKAGE_ID_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
_VERSION_NAME_RE = re.compile(r"^[0-9]+\.[0-9]+(\.[0-9]+)?(-[A-Za-z0-9.]+)?$")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]")
_SLUG_RE = re.compile(r"[^a-z0-9]+")

_RESERVED_KEYWORDS: Set[str] = {
    # Java keywords
    "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char",
    "class", "const", "continue", "default", "do", "double", "else", "enum",
    "extends", "final", "finally", "float", "for", "goto", "if", "implements",
    "import", "instanceof", "int", "interface", "long", "native", "new",
    "package", "private", "protected", "public", "return", "short", "static",
    "strictfp", "super", "switch", "synchronized", "this", "throw", "throws",
    "transient", "try", "void", "volatile", "while", "true", "false", "null",
    # Kotlin hard keywords
    "as", "fun", "in", "is", "object", "typealias", "typeof", "val", "var", "when",
}


class AndroidCompileError(DPLError):
    """Raised when a DPL program or Android build option is invalid/unsupported."""

    stage = "compiler"


def validate_package_id(package_id: str) -> str:
    """Validate an Android applicationId / Kotlin package identifier."""
    if not isinstance(package_id, str):
        raise AndroidCompileError("Package ID must be a string.", line=1, column=1)
    cleaned = package_id.strip()
    if not cleaned or len(cleaned) > 128:
        raise AndroidCompileError(
            "Package ID must be between 3 and 128 characters (e.g. 'com.example.myapp').",
            line=1,
            column=1,
        )
    if not _PACKAGE_ID_RE.match(cleaned):
        raise AndroidCompileError(
            f"Invalid Android package ID '{cleaned}'. Use lowercase dot-separated segments like 'com.example.dolphinapp'.",
            line=1,
            column=1,
        )
    for seg in cleaned.split("."):
        if seg in _RESERVED_KEYWORDS:
            raise AndroidCompileError(
                f"Invalid Android package ID '{cleaned}': segment '{seg}' is a reserved Java/Kotlin keyword.",
                line=1,
                column=1,
            )
    return cleaned


def validate_permissions(permissions: Optional[Sequence[str]]) -> List[str]:
    """Validate and deduplicate explicit Android capability permission keys."""
    if permissions is None:
        return []
    out: List[str] = []
    seen: Set[str] = set()
    allowed = set(ALLOWED_ANDROID_PERMISSIONS)
    for perm in permissions:
        if not isinstance(perm, str) or perm not in allowed:
            valid_list = ", ".join(ALLOWED_ANDROID_PERMISSIONS)
            raise AndroidCompileError(
                f"Invalid Android permission {perm!r}. Allowed keys: {valid_list}.",
                line=1,
                column=1,
            )
        if perm not in seen:
            seen.add(perm)
            out.append(perm)
    return out


def default_package_id_for_app(app_name: str) -> str:
    slug = _SLUG_RE.sub("", (app_name or "dolphinapp").lower())
    if not slug or not slug[0].isalpha() or slug in _RESERVED_KEYWORDS:
        slug = f"app{slug}" if slug else "dolphinapp"
    return f"com.dolphin.{slug[:40]}"


def _safe_filename(name: Optional[str]) -> str:
    base = (name or "main.dpl").replace("\\", "/").split("/")[-1].strip()
    cleaned = _SAFE_FILENAME_RE.sub("_", base)
    if not cleaned or cleaned in (".", ".."):
        return "main.dpl"
    if not cleaned.endswith(".dpl"):
        cleaned = f"{cleaned}.dpl"
    return cleaned[:80]


def _xml_attr(value: str) -> str:
    return xml_escape(value, {'"': "&quot;", "'": "&apos;"})


def _android_string_xml(value: str) -> str:
    """Escape text for Android res/values/strings.xml (handles apostrophes/quotes/XML)."""
    escaped = value.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"').replace("\n", "\\n")
    return xml_escape(escaped)


def _kt_string(value: str) -> str:
    """Emit a safe Kotlin double-quoted string literal.

    Escapes `$` as `\\$` to completely prevent Kotlin string template injection.
    """
    out: List[str] = ['"']
    for ch in value:
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "$":
            out.append("\\$")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif code < 0x20 or code > 0x7E:
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _kt_const(value: Any) -> str:
    """Emit a safe Kotlin constant literal for a DPL primitive."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return f"{value}L" if abs(value) > 2_147_483_647 else f"{value}.0"
    if isinstance(value, float):
        if value != value:  # NaN
            return "Double.NaN"
        return repr(value)
    if isinstance(value, str):
        return _kt_string(value)
    return _kt_string(str(value))


@dataclass
class _KtEmitter:
    lines: List[str]

    def __init__(self) -> None:
        self.lines = []

    def emit(self, text: str = "") -> None:
        self.lines.append(text)

    def render(self) -> str:
        return "\n".join(self.lines) + "\n"


class KotlinComposeAndroidBackend(AndroidBackend):
    """Concrete AndroidBackend targeting Kotlin 2.0 + Jetpack Compose (Material 3)."""

    target_name = "android-kotlin"
    status = "implemented"

    def __init__(
        self,
        *,
        package_id: str = "com.dolphin.app",
        permissions: Optional[Sequence[str]] = None,
        include_firebase: bool = False,
        min_sdk: int = 24,
        target_sdk: int = 35,
        version_name: str = "1.0.0",
        version_code: int = 1,
        source_filename: str = "main.dpl",
        imported_modules: Optional[Sequence[str]] = None,
        default_inputs: Optional[Sequence[str]] = None,
    ) -> None:
        self.package_id = validate_package_id(package_id)
        self.permissions = validate_permissions(permissions)
        self.include_firebase = bool(include_firebase)
        if not isinstance(min_sdk, int) or min_sdk < 24 or min_sdk > 35:
            raise AndroidCompileError("minSdk must be an integer between 24 and 35.", line=1, column=1)
        if not isinstance(target_sdk, int) or target_sdk < 33 or target_sdk > 35 or target_sdk < min_sdk:
            raise AndroidCompileError("targetSdk must be between 33 and 35 and >= minSdk.", line=1, column=1)
        if not isinstance(version_code, int) or version_code < 1 or version_code > 2_100_000_000:
            raise AndroidCompileError("versionCode must be a positive integer.", line=1, column=1)
        if not isinstance(version_name, str) or not _VERSION_NAME_RE.match(version_name.strip()):
            raise AndroidCompileError(
                "versionName must follow semantic versioning (e.g. '1.0.0').",
                line=1,
                column=1,
            )
        self.min_sdk = min_sdk
        self.target_sdk = target_sdk
        self.version_name = version_name.strip()
        self.version_code = version_code
        self.source_filename = _safe_filename(source_filename)
        self.imported_modules = sorted(set(imported_modules or ()))
        self.default_inputs = [str(x) for x in (default_inputs or ())]
        if self.include_firebase and "internet" not in self.permissions:
            self.permissions.append("internet")

    @property
    def _pkg_path(self) -> str:
        return self.package_id.replace(".", "/")

    def configure_manifest(self, package_id: str, permissions: Sequence[str]) -> str:
        """Return a hardened AndroidManifest.xml with strictly validated permissions."""
        validate_package_id(package_id)
        valid_perms = validate_permissions(permissions)

        perm_lines: List[str] = []
        feature_lines: List[str] = []
        seen_features: Set[str] = set()

        for key in valid_perms:
            meta = PERMISSION_METADATA[key]
            for mp in meta["manifestPermissions"]:
                if mp == "android.permission.BLUETOOTH_SCAN":
                    perm_lines.append(
                        f'    <uses-permission android:name="{_xml_attr(mp)}" android:usesPermissionFlags="neverForLocation" />'
                    )
                else:
                    perm_lines.append(f'    <uses-permission android:name="{_xml_attr(mp)}" />')
            for legacy_perm, max_sdk in meta.get("legacyPermissions", []):
                perm_lines.append(
                    f'    <uses-permission android:name="{_xml_attr(legacy_perm)}" android:maxSdkVersion="{max_sdk}" />'
                )
            for feat_name, required in meta.get("features", []):
                if feat_name not in seen_features:
                    seen_features.add(feat_name)
                    req_str = "true" if required else "false"
                    feature_lines.append(
                        f'    <uses-feature android:name="{_xml_attr(feat_name)}" android:required="{req_str}" />'
                    )

        header_blocks: List[str] = []
        if perm_lines:
            header_blocks.append("\n".join(perm_lines))
        if feature_lines:
            header_blocks.append("\n".join(feature_lines))
        perms_section = ("\n\n" + "\n\n".join(header_blocks) + "\n") if header_blocks else "\n"

        return f"""<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android">{perms_section}
    <application
        android:allowBackup="false"
        android:label="@string/app_name"
        android:supportsRtl="true"
        android:theme="@style/Theme.DolphinApp"
        android:usesCleartextTraffic="false">
        <activity
            android:name=".MainActivity"
            android:exported="true"
            android:theme="@style/Theme.DolphinApp">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>

</manifest>
"""

    def emit(self, app_name: str, instructions: Sequence[IRInstruction]) -> List[BuildArtifact]:
        """Verify and lower DPL IR into an exportable Android Studio project."""
        verified = IRVerifier().verify(instructions)
        resolved_app = (app_name or verified.app_name or "DolphinApp").strip() or "DolphinApp"
        return self.emit_verified(resolved_app, verified)

    def emit_verified(self, app_name: str, program: VerifiedIRProgram) -> List[BuildArtifact]:
        """Lower a verified DPL IR program into Kotlin + Jetpack Compose project files."""
        self._validate_supported_imports_and_calls(program)

        pkg_root = f"app/src/main/java/{self._pkg_path}"
        artifacts: List[BuildArtifact] = [
            BuildArtifact(".gitignore", self._emit_gitignore(), self.target_name),
            BuildArtifact("settings.gradle.kts", self._emit_settings_gradle(app_name), self.target_name),
            BuildArtifact("build.gradle.kts", self._emit_root_build_gradle(), self.target_name),
            BuildArtifact("gradle.properties", self._emit_gradle_properties(), self.target_name),
            BuildArtifact(
                "gradle/wrapper/gradle-wrapper.properties",
                self._emit_gradle_wrapper_properties(),
                self.target_name,
            ),
            BuildArtifact("app/proguard-rules.pro", self._emit_proguard_rules(), self.target_name),
            BuildArtifact("app/build.gradle.kts", self._emit_app_build_gradle(), self.target_name),
            BuildArtifact(
                "app/src/main/AndroidManifest.xml",
                self.configure_manifest(self.package_id, self.permissions),
                self.target_name,
            ),
            BuildArtifact("app/src/main/res/values/strings.xml", self._emit_strings_xml(app_name), self.target_name),
            BuildArtifact("app/src/main/res/values/themes.xml", self._emit_themes_xml(), self.target_name),
            BuildArtifact(f"{pkg_root}/runtime/DplRuntime.kt", self._emit_dpl_runtime_kt(), self.target_name),
            BuildArtifact(
                f"{pkg_root}/program/DplProgram.kt",
                self._emit_dpl_program_kt(app_name, program),
                self.target_name,
            ),
            BuildArtifact(f"{pkg_root}/ui/theme/Theme.kt", self._emit_theme_kt(), self.target_name),
            BuildArtifact(
                f"{pkg_root}/ui/components/DplComponents.kt",
                self._emit_components_kt(),
                self.target_name,
            ),
            BuildArtifact(
                f"{pkg_root}/ui/screens/HomeScreen.kt",
                self._emit_home_screen_kt(),
                self.target_name,
            ),
            BuildArtifact(
                f"{pkg_root}/ui/screens/VariablesScreen.kt",
                self._emit_variables_screen_kt(),
                self.target_name,
            ),
            BuildArtifact(
                f"{pkg_root}/ui/screens/CapabilitiesScreen.kt",
                self._emit_capabilities_screen_kt(),
                self.target_name,
            ),
            BuildArtifact(
                f"{pkg_root}/ui/navigation/DplNavGraph.kt",
                self._emit_nav_graph_kt(),
                self.target_name,
            ),
            BuildArtifact(f"{pkg_root}/MainActivity.kt", self._emit_main_activity_kt(), self.target_name),
        ]

        if "camera" in self.permissions:
            artifacts.append(
                BuildArtifact(
                    f"{pkg_root}/capabilities/CameraCapability.kt",
                    self._emit_camera_capability_kt(),
                    self.target_name,
                )
            )
        if "location" in self.permissions:
            artifacts.append(
                BuildArtifact(
                    f"{pkg_root}/capabilities/LocationCapability.kt",
                    self._emit_location_capability_kt(),
                    self.target_name,
                )
            )
        if "bluetooth" in self.permissions:
            artifacts.append(
                BuildArtifact(
                    f"{pkg_root}/capabilities/BluetoothCapability.kt",
                    self._emit_bluetooth_capability_kt(),
                    self.target_name,
                )
            )
        if self.include_firebase:
            artifacts.append(
                BuildArtifact(
                    f"{pkg_root}/firebase/FirebaseConfig.kt",
                    self._emit_firebase_config_kt(),
                    self.target_name,
                )
            )
            artifacts.append(
                BuildArtifact(
                    "app/google-services.json.template",
                    self._emit_google_services_template(),
                    self.target_name,
                )
            )

        artifacts.append(
            BuildArtifact("README.md", self._emit_readme(app_name, program), self.target_name)
        )
        return artifacts

    def _validate_supported_imports_and_calls(self, program: VerifiedIRProgram) -> None:
        for mod in self.imported_modules:
            if mod in PRIVILEGED_SERVER_ONLY_MODULES:
                raise AndroidCompileError(
                    f"Module '{mod}' requires a restricted server-side capability and cannot be embedded directly inside an offline Android binary.",
                    line=1,
                    column=1,
                    hint="Keep AI/HTTP/server secrets behind a backend API instead of shipping API keys in mobile clients.",
                )
            if mod not in SUPPORTED_STDLIB_MODULES:
                supported = ", ".join(sorted(SUPPORTED_STDLIB_MODULES))
                raise AndroidCompileError(
                    f"Standard library module '{mod}' is not yet supported by the android-kotlin backend (supported: {supported}).",
                    line=1,
                    column=1,
                )

        for ins in program.instructions:
            if ins.op != IROpcode.CALL:
                continue
            callee = str(ins.args[0].value)
            if "." in callee:
                mod, fn_name = callee.split(".", 1)
                if mod in PRIVILEGED_SERVER_ONLY_MODULES:
                    raise AndroidCompileError(
                        f"Call '{callee}()' requires a server-side capability and is not supported in standalone Android exports.",
                        line=ins.line,
                        column=1,
                    )
                if mod not in SUPPORTED_STDLIB_MODULES or fn_name not in SUPPORTED_STDLIB_MODULES[mod]:
                    raise AndroidCompileError(
                        f"Function '{callee}()' is not yet implemented in the android-kotlin runtime.",
                        line=ins.line,
                        column=1,
                    )

    # ------------------------------------------------------------------
    # IR -> Kotlin Code Generation (`DplProgram.kt`)
    # ------------------------------------------------------------------

    def _emit_dpl_program_kt(self, app_name: str, program: VerifiedIRProgram) -> str:
        em = _KtEmitter()
        em.emit(f"package {self.package_id}.program")
        em.emit("")
        em.emit(f"import {self.package_id}.runtime.DplAppMeta")
        em.emit(f"import {self.package_id}.runtime.DplClosure")
        em.emit(f"import {self.package_id}.runtime.DplExecutionResult")
        em.emit(f"import {self.package_id}.runtime.DplFrame")
        em.emit(f"import {self.package_id}.runtime.DplRuntime")
        em.emit(f"import {self.package_id}.runtime.DplRuntimeException")
        em.emit("")

        uses_input = any(ins.op == IROpcode.INPUT for ins in program.instructions)
        default_inputs_kt = ", ".join(_kt_string(s) for s in self.default_inputs)
        perms_kt = ", ".join(_kt_string(p) for p in self.permissions)

        em.emit("object DplProgram {")
        em.emit("    val meta: DplAppMeta = DplAppMeta(")
        em.emit(f"        appName = {_kt_string(app_name)},")
        em.emit(f"        packageId = {_kt_string(self.package_id)},")
        em.emit(f"        dplVersion = {_kt_string(program.version or '1.0')},")
        em.emit(f"        sourceFile = {_kt_string(self.source_filename)},")
        em.emit(f"        usesInput = {'true' if uses_input else 'false'},")
        em.emit(f"        defaultInputs = listOf({default_inputs_kt}),")
        em.emit(f"        permissions = listOf({perms_kt}),")
        em.emit(f"        firebaseEnabled = {'true' if self.include_firebase else 'false'},")
        em.emit(f"        irInstructionCount = {len(program.instructions)}")
        em.emit("    )")
        em.emit("")

        ordered_funcs: List[VMFunction] = sorted(
            program.func_by_begin_ip.values(), key=lambda f: f.entry_ip
        )
        fn_kt_names: Dict[int, str] = {
            fn.entry_ip - 1: f"dplFn{idx}" for idx, fn in enumerate(ordered_funcs)
        }

        em.emit("    fun run(inputs: List<String> = emptyList(), onPrint: ((String) -> Unit)? = null): DplExecutionResult {")
        em.emit("        val rt = DplRuntime(inputs = inputs, onPrint = onPrint)")
        em.emit("        val rootFrame = DplFrame(\"START\", null)")
        for fn in ordered_funcs:
            if fn.top_level:
                kt_name = fn_kt_names[fn.entry_ip - 1]
                params_kt = ", ".join(_kt_string(p) for p in fn.params)
                em.emit(
                    f"        rootFrame.locals[{_kt_string(fn.name)}] = DplClosure({_kt_string(fn.name)}, listOf({params_kt}), rootFrame, ::{kt_name})"
                )
        em.emit("        dplStart(rt, rootFrame)")
        em.emit("        return rt.snapshot(meta, rootFrame)")
        em.emit("    }")
        em.emit("")

        for fn in ordered_funcs:
            kt_name = fn_kt_names[fn.entry_ip - 1]
            self._emit_kt_region(
                em=em,
                kt_fn_name=kt_name,
                dpl_name=fn.name,
                start_ip=fn.entry_ip,
                end_ip=fn.end_ip,
                is_function=True,
                program=program,
                fn_kt_names=fn_kt_names,
            )
            em.emit("")

        self._emit_kt_region(
            em=em,
            kt_fn_name="dplStart",
            dpl_name="START",
            start_ip=program.start_ip,
            end_ip=len(program.instructions),
            is_function=False,
            program=program,
            fn_kt_names=fn_kt_names,
        )

        em.emit("}")
        return em.render()

    def _collect_region_ips(
        self, start_ip: int, end_ip: int, program: VerifiedIRProgram
    ) -> List[int]:
        ips: List[int] = []
        ip = start_ip
        while ip < end_ip:
            ins = program.instructions[ip]
            if ins.op == IROpcode.FUNC_BEGIN:
                nested = program.func_by_begin_ip[ip]
                ip = nested.end_ip + 1
                continue
            ips.append(ip)
            ip += 1
        return ips

    def _emit_kt_region(
        self,
        *,
        em: _KtEmitter,
        kt_fn_name: str,
        dpl_name: str,
        start_ip: int,
        end_ip: int,
        is_function: bool,
        program: VerifiedIRProgram,
        fn_kt_names: Dict[int, str],
    ) -> None:
        region_ips = self._collect_region_ips(start_ip, end_ip, program)
        safe_comment = dpl_name.replace("\n", " ").replace("\r", " ")
        em.emit(f"    // Lowered DPL IR region: {safe_comment}")
        em.emit(f"    private fun {kt_fn_name}(rt: DplRuntime, frame: DplFrame): Any? {{")
        if not region_ips:
            em.emit("        return null")
            em.emit("    }")
            return

        region_set = set(region_ips)
        block_starts: Set[int] = {region_ips[0]}
        for idx, ip in enumerate(region_ips):
            ins = program.instructions[ip]
            if ins.op == IROpcode.LABEL:
                block_starts.add(ip)
            elif ins.op == IROpcode.JMP:
                lbl_name = str(ins.args[0].value)
                redirect = program.continue_redirects.get(ip)
                target_ip = redirect if redirect is not None else program.labels[lbl_name]
                if target_ip in region_set:
                    block_starts.add(target_ip)
                if idx + 1 < len(region_ips):
                    block_starts.add(region_ips[idx + 1])
            elif ins.op == IROpcode.JMP_IF_FALSE:
                target_ip = program.labels[str(ins.args[1].value)]
                if target_ip in region_set:
                    block_starts.add(target_ip)
                if idx + 1 < len(region_ips):
                    block_starts.add(region_ips[idx + 1])
            elif ins.op in (IROpcode.RET, IROpcode.HALT):
                if idx + 1 < len(region_ips):
                    block_starts.add(region_ips[idx + 1])

        ordered_starts = sorted(block_starts)
        blocks: List[Tuple[int, List[int]]] = []
        current_start = ordered_starts[0]
        current_ips: List[int] = []
        for ip in region_ips:
            if ip in block_starts and current_ips:
                blocks.append((current_start, current_ips))
                current_start = ip
                current_ips = [ip]
            else:
                current_ips.append(ip)
        if current_ips:
            blocks.append((current_start, current_ips))

        em.emit(f"        var pc = {region_ips[0]}")
        em.emit("        var prevPc = -1")
        em.emit("        while (true) {")
        em.emit("            when (pc) {")

        for b_idx, (b_start, b_ips) in enumerate(blocks):
            next_block_ip = blocks[b_idx + 1][0] if b_idx + 1 < len(blocks) else -1
            em.emit(f"                {b_start} -> {{")
            terminated = False
            for ip in b_ips:
                ins = program.instructions[ip]
                em.emit(f"                    rt.step({ins.line})")
                terminated = self._emit_kt_instruction(
                    em=em,
                    ip=ip,
                    ins=ins,
                    is_function=is_function,
                    program=program,
                    fn_kt_names=fn_kt_names,
                )
                if terminated:
                    break
                em.emit(f"                    prevPc = {ip}")
            if not terminated:
                if next_block_ip >= 0:
                    em.emit(f"                    pc = {next_block_ip}")
                else:
                    em.emit("                    return null")
            em.emit("                }")

        em.emit("                else -> throw DplRuntimeException(\"Invalid IR block target.\", 1, 1, \"INTERNAL_PC\")")
        em.emit("            }")
        em.emit("        }")
        em.emit("    }")

    def _kt_operand(self, op: TypedOperand, line: int) -> str:
        if op.kind == OperandKind.TEMP:
            return f"rt.readTemp(frame, {_kt_string(str(op.value))}, {line})"
        if op.kind == OperandKind.VAR:
            return f"rt.getVar(frame, {_kt_string(str(op.value))}, {line})"
        if op.kind == OperandKind.CONST:
            return _kt_const(op.value)
        if op.kind == OperandKind.NULL:
            return "null"
        raise AndroidCompileError(f"Unsupported IR operand kind '{op.kind.value}'.", line=line, column=1)

    def _kt_write_target(self, target: Optional[TypedOperand], expr: str, line: int) -> str:
        if target is None:
            return expr
        if target.kind == OperandKind.TEMP:
            return f"frame.temps[{_kt_string(str(target.value))}] = {expr}"
        if target.kind == OperandKind.VAR:
            return f"rt.setVar(frame, {_kt_string(str(target.value))}, {expr}, {line})"
        raise AndroidCompileError(f"Unsupported IR target kind '{target.kind.value}'.", line=line, column=1)

    def _emit_kt_instruction(
        self,
        *,
        em: _KtEmitter,
        ip: int,
        ins: TypedInstruction,
        is_function: bool,
        program: VerifiedIRProgram,
        fn_kt_names: Dict[int, str],
    ) -> bool:
        op = ins.op
        ln = ins.line
        ind = "                    "

        if op in (IROpcode.HEADER, IROpcode.APP):
            return False

        if op == IROpcode.LABEL:
            rep_meta = program.repeat_loops.get(ip)
            rng_meta = program.range_loops_by_header.get(ip)
            restore_vars = program.range_loops_by_end.get(ip)
            em.emit(f"{ind}if (prevPc < {ip}) {{")
            em.emit(f"{ind}    frame.loopCounts.remove({ip})")
            if rep_meta is not None:
                lim = self._kt_operand(rep_meta.limit_operand, rep_meta.line)
                em.emit(f"{ind}    rt.validateRepeatCount({lim}, {rep_meta.line})")
            if rng_meta is not None:
                end_e = self._kt_operand(rng_meta.end_operand, rng_meta.line)
                em.emit(f"{ind}    rt.validateRangeBounds(frame, {_kt_string(rng_meta.var_name)}, {end_e}, {rng_meta.line})")
            em.emit(f"{ind}}}")
            if restore_vars:
                for vname in restore_vars:
                    em.emit(f"{ind}rt.restoreRangeVar(frame, {_kt_string(vname)})")
            return False

        if op == IROpcode.HALT:
            em.emit(f"{ind}return null")
            return True

        if op == IROpcode.JMP:
            lbl_name = str(ins.args[0].value)
            if lbl_name.startswith("L_SKIPFUNC_") and (ip + 1) in program.func_by_begin_ip:
                nested = program.func_by_begin_ip[ip + 1]
                n_kt = fn_kt_names[ip + 1]
                params_kt = ", ".join(_kt_string(p) for p in nested.params)
                em.emit(
                    f"{ind}frame.locals[{_kt_string(nested.name)}] = DplClosure({_kt_string(nested.name)}, listOf({params_kt}), frame, ::{n_kt})"
                )
            redirect = program.continue_redirects.get(ip)
            target_ip = redirect if redirect is not None else program.labels[lbl_name]
            if target_ip <= ip:
                em.emit(f"{ind}rt.checkLoopBackedge(frame, {target_ip}, {ln})")
            em.emit(f"{ind}prevPc = {ip}")
            em.emit(f"{ind}pc = {target_ip}")
            return True

        if op == IROpcode.JMP_IF_FALSE:
            cond = self._kt_operand(ins.args[0], ln)
            target_ip = program.labels[str(ins.args[1].value)]
            em.emit(f"{ind}if (!rt.isTruthy({cond})) {{")
            if target_ip <= ip:
                em.emit(f"{ind}    rt.checkLoopBackedge(frame, {target_ip}, {ln})")
            em.emit(f"{ind}    prevPc = {ip}")
            em.emit(f"{ind}    pc = {target_ip}")
            em.emit(f"{ind}    continue")
            em.emit(f"{ind}}}")
            return False

        if op == IROpcode.LOAD_CONST:
            em.emit(f"{ind}{self._kt_write_target(ins.target, _kt_const(ins.args[0].value), ln)}")
            return False

        if op == IROpcode.LOAD:
            v = _kt_string(str(ins.args[0].value))
            em.emit(f"{ind}{self._kt_write_target(ins.target, f'rt.getVar(frame, {v}, {ln})', ln)}")
            return False

        if op == IROpcode.DECL_STORE:
            assert ins.target is not None
            v = _kt_string(str(ins.target.value))
            if ip in program.range_loops_by_decl:
                em.emit(f"{ind}rt.saveRangeVar(frame, {v})")
            val = self._kt_operand(ins.args[0], ln)
            em.emit(f"{ind}frame.locals[{v}] = {val}")
            return False

        if op == IROpcode.STORE:
            assert ins.target is not None
            v = _kt_string(str(ins.target.value))
            val = self._kt_operand(ins.args[0], ln)
            em.emit(f"{ind}rt.setVar(frame, {v}, {val}, {ln})")
            return False

        if op in (IROpcode.ADD, IROpcode.SUB, IROpcode.MUL, IROpcode.DIV, IROpcode.MOD):
            method = op.value.lower()
            l_e = self._kt_operand(ins.args[0], ln)
            r_e = self._kt_operand(ins.args[1], ln)
            em.emit(f"{ind}{self._kt_write_target(ins.target, f'rt.{method}({l_e}, {r_e}, {ln})', ln)}")
            return False

        if op == IROpcode.CMP_EQ:
            l_e = self._kt_operand(ins.args[0], ln)
            r_e = self._kt_operand(ins.args[1], ln)
            em.emit(f"{ind}{self._kt_write_target(ins.target, f'rt.eq({l_e}, {r_e})', ln)}")
            return False

        if op == IROpcode.CMP_NE:
            l_e = self._kt_operand(ins.args[0], ln)
            r_e = self._kt_operand(ins.args[1], ln)
            em.emit(f"{ind}{self._kt_write_target(ins.target, f'!rt.eq({l_e}, {r_e})', ln)}")
            return False

        if op in (IROpcode.CMP_LT, IROpcode.CMP_LE, IROpcode.CMP_GT, IROpcode.CMP_GE):
            sym = {
                IROpcode.CMP_LT: "<",
                IROpcode.CMP_LE: "<=",
                IROpcode.CMP_GT: ">",
                IROpcode.CMP_GE: ">=",
            }[op]
            l_e = self._kt_operand(ins.args[0], ln)
            r_e = self._kt_operand(ins.args[1], ln)
            em.emit(f"{ind}{self._kt_write_target(ins.target, f'rt.cmp({_kt_string(sym)}, {l_e}, {r_e}, {ln})', ln)}")
            return False

        if op == IROpcode.LOGIC_AND:
            l_e = self._kt_operand(ins.args[0], ln)
            r_e = self._kt_operand(ins.args[1], ln)
            em.emit(f"{ind}{self._kt_write_target(ins.target, f'(rt.isTruthy({l_e}) && rt.isTruthy({r_e}))', ln)}")
            return False

        if op == IROpcode.LOGIC_OR:
            l_e = self._kt_operand(ins.args[0], ln)
            r_e = self._kt_operand(ins.args[1], ln)
            em.emit(f"{ind}{self._kt_write_target(ins.target, f'(rt.isTruthy({l_e}) || rt.isTruthy({r_e}))', ln)}")
            return False

        if op == IROpcode.UNOP_NEG:
            v_e = self._kt_operand(ins.args[0], ln)
            em.emit(f"{ind}{self._kt_write_target(ins.target, f'rt.neg({v_e}, {ln})', ln)}")
            return False

        if op == IROpcode.UNOP_NOT:
            v_e = self._kt_operand(ins.args[0], ln)
            em.emit(f"{ind}{self._kt_write_target(ins.target, f'!rt.isTruthy({v_e})', ln)}")
            return False

        if op == IROpcode.LIST_NEW:
            items = ", ".join(self._kt_operand(a, ln) for a in ins.args)
            em.emit(f"{ind}{self._kt_write_target(ins.target, f'rt.makeList(listOf({items}), {ln})', ln)}")
            return False

        if op == IROpcode.MAP_NEW:
            pairs = ", ".join(self._kt_operand(a, ln) for a in ins.args)
            em.emit(f"{ind}{self._kt_write_target(ins.target, f'rt.makeMap(listOf({pairs}), {ln})', ln)}")
            return False

        if op == IROpcode.INDEX_GET:
            t_e = self._kt_operand(ins.args[0], ln)
            i_e = self._kt_operand(ins.args[1], ln)
            em.emit(f"{ind}{self._kt_write_target(ins.target, f'rt.indexGet({t_e}, {i_e}, {ln})', ln)}")
            return False

        if op == IROpcode.INDEX_SET:
            t_e = self._kt_operand(ins.args[0], ln)
            i_e = self._kt_operand(ins.args[1], ln)
            v_e = self._kt_operand(ins.args[2], ln)
            em.emit(f"{ind}rt.indexSet({t_e}, {i_e}, {v_e}, {ln})")
            return False

        if op == IROpcode.PRINT:
            args_kt = ", ".join(self._kt_operand(a, ln) for a in ins.args)
            em.emit(f"{ind}rt.print(listOf({args_kt}), {ln})")
            return False

        if op == IROpcode.INPUT:
            prompt_op = ins.args[0]
            prompt_kt = "null" if prompt_op.kind == OperandKind.NULL else self._kt_operand(prompt_op, ln)
            assert ins.target is not None
            if ins.target.kind == OperandKind.VAR:
                em.emit(f"{ind}frame.locals[{_kt_string(str(ins.target.value))}] = rt.readInput({prompt_kt}, {ln})")
            else:
                em.emit(f"{ind}frame.temps[{_kt_string(str(ins.target.value))}] = rt.readInput({prompt_kt}, {ln})")
            return False

        if op == IROpcode.CALL:
            callee = _kt_string(str(ins.args[0].value))
            args_kt = ", ".join(self._kt_operand(a, ln) for a in ins.args[1:])
            em.emit(f"{ind}{self._kt_write_target(ins.target, f'rt.call(frame, {callee}, listOf({args_kt}), {ln})', ln)}")
            return False

        if op == IROpcode.RET:
            if not is_function:
                em.emit(f"{ind}throw DplRuntimeException(\"RETURN executed outside of a function.\", {ln}, 1, \"INVALID_RETURN\")")
                return True
            ret_e = self._kt_operand(ins.args[0], ln)
            em.emit(f"{ind}return {ret_e}")
            return True

        raise AndroidCompileError(f"Unsupported IR opcode '{op.value}'.", line=ln, column=1)

    # ------------------------------------------------------------------
    # Gradle & Resource Templates
    # ------------------------------------------------------------------

    def _emit_gitignore(self) -> str:
        return """*.iml
.gradle/
/local.properties
/.idea/
.DS_Store
/build/
/app/build/
/captures/
.cxx/
# Keep real Firebase configuration out of version control
app/google-services.json
"""

    def _emit_settings_gradle(self, app_name: str) -> str:
        return f"""pluginManagement {{
    repositories {{
        google {{
            content {{
                includeGroupByRegex("com\\\\.android.*")
                includeGroupByRegex("com\\\\.google.*")
                includeGroupByRegex("androidx.*")
            }}
        }}
        mavenCentral()
        gradlePluginPortal()
    }}
}}

dependencyResolutionManagement {{
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {{
        google()
        mavenCentral()
    }}
}}

rootProject.name = {_kt_string(app_name)}
include(":app")
"""

    def _emit_root_build_gradle(self) -> str:
        firebase_plugin = (
            '\n    id("com.google.gms.google-services") version "4.4.2" apply false'
            if self.include_firebase
            else ""
        )
        return f"""plugins {{
    id("com.android.application") version "8.7.2" apply false
    id("org.jetbrains.kotlin.android") version "2.0.21" apply false
    id("org.jetbrains.kotlin.plugin.compose") version "2.0.21" apply false{firebase_plugin}
}}
"""

    def _emit_gradle_properties(self) -> str:
        return """org.gradle.jvmargs=-Xmx2048m -Dfile.encoding=UTF-8
android.useAndroidX=true
kotlin.code.style=official
android.nonTransitiveRClass=true
"""

    def _emit_gradle_wrapper_properties(self) -> str:
        return """distributionBase=GRADLE_USER_HOME
distributionPath=wrapper/dists
distributionUrl=https\\://services.gradle.org/distributions/gradle-8.9-bin.zip
networkTimeout=10000
validateDistributionUrl=true
zipStoreBase=GRADLE_USER_HOME
zipStorePath=wrapper/dists
"""

    def _emit_proguard_rules(self) -> str:
        return """# Dolphin Language (DPL) generated ProGuard rules
-keep class **.program.DplProgram { *; }
"""

    def _emit_app_build_gradle(self) -> str:
        extra_deps: List[str] = []
        if self.include_firebase:
            extra_deps.append('    implementation(platform("com.google.firebase:firebase-bom:33.6.0"))')
            extra_deps.append('    implementation("com.google.firebase:firebase-analytics")')
        extra_deps_block = ("\n" + "\n".join(extra_deps)) if extra_deps else ""

        conditional_firebase = ""
        if self.include_firebase:
            conditional_firebase = """
// Apply Google Services plugin only once app/google-services.json is provided locally.
if (file("google-services.json").exists()) {
    apply(plugin = "com.google.gms.google-services")
}
"""

        return f"""plugins {{
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}}
{conditional_firebase}
android {{
    namespace = {_kt_string(self.package_id)}
    compileSdk = {self.target_sdk}

    defaultConfig {{
        applicationId = {_kt_string(self.package_id)}
        minSdk = {self.min_sdk}
        targetSdk = {self.target_sdk}
        versionCode = {self.version_code}
        versionName = {_kt_string(self.version_name)}

        vectorDrawables {{
            useSupportLibrary = true
        }}
    }}

    buildTypes {{
        release {{
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
        }}
    }}

    compileOptions {{
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }}

    kotlinOptions {{
        jvmTarget = "17"
    }}

    buildFeatures {{
        compose = true
    }}

    packaging {{
        resources {{
            excludes += "/META-INF/{{AL2.0,LGPL2.1}}"
        }}
    }}
}}

dependencies {{
    val composeBom = platform("androidx.compose:compose-bom:2024.10.01")
    implementation(composeBom)
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-graphics")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.navigation:navigation-compose:2.8.4"){extra_deps_block}

    debugImplementation("androidx.compose.ui:ui-tooling")
}}
"""

    def _emit_strings_xml(self, app_name: str) -> str:
        return f"""<?xml version="1.0" encoding="utf-8"?>
<resources>
    <string name="app_name">{_android_string_xml(app_name)}</string>
</resources>
"""

    def _emit_themes_xml(self) -> str:
        return """<?xml version="1.0" encoding="utf-8"?>
<resources>
    <style name="Theme.DolphinApp" parent="android:Theme.Material.NoActionBar" />
</resources>
"""

    # ------------------------------------------------------------------
    # Kotlin Runtime (`DplRuntime.kt`)
    # ------------------------------------------------------------------

    def _emit_dpl_runtime_kt(self) -> str:
        return f"""package {self.package_id}.runtime

import java.math.BigDecimal
import java.math.RoundingMode
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.ln
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.math.tan
import kotlin.math.truncate

data class DplAppMeta(
    val appName: String,
    val packageId: String,
    val dplVersion: String,
    val sourceFile: String,
    val usesInput: Boolean,
    val defaultInputs: List<String>,
    val permissions: List<String>,
    val firebaseEnabled: Boolean,
    val irInstructionCount: Int,
)

data class DplVariableSnapshot(
    val name: String,
    val type: String,
    val value: String,
)

data class DplExecutionResult(
    val appName: String,
    val dplVersion: String,
    val output: List<String>,
    val steps: Int,
    val inputsConsumed: Int,
    val variables: List<DplVariableSnapshot>,
)

class DplRuntimeException(
    message: String,
    val line: Int = 1,
    val column: Int = 1,
    val code: String = "RUNTIME_ERROR",
    val hint: String? = null,
) : RuntimeException(message)

class DplClosure(
    val name: String,
    val params: List<String>,
    val parent: DplFrame?,
    val body: (DplRuntime, DplFrame) -> Any?,
)

class DplFrame(
    val fnName: String,
    val parent: DplFrame? = null,
) {{
    val locals: MutableMap<String, Any?> = LinkedHashMap()
    val temps: MutableMap<String, Any?> = HashMap()
    val loopCounts: MutableMap<Int, Int> = HashMap()
    val savedRangeVars: MutableMap<String, ArrayDeque<Pair<Boolean, Any?>>> = HashMap()
}}

class DplRuntime(
    inputs: List<String> = emptyList(),
    private val onPrint: ((String) -> Unit)? = null,
    private val maxSteps: Int = {DEFAULT_VM_MAX_STEPS},
    private val maxLoopIterations: Int = {MAX_LOOP_ITERATIONS},
    private val maxCallDepth: Int = {MAX_CALL_DEPTH},
    private val maxOutputLines: Int = {MAX_OUTPUT_LINES},
    private val maxStringLen: Int = {MAX_STRING_LEN},
    private val maxCollectionItems: Int = {MAX_COLLECTION_ITEMS},
    private val maxOutputChars: Int = {MAX_TOTAL_OUTPUT_CHARS},
) {{
    private val inputQueue: List<String> = inputs.toList()
    private var inputIndex: Int = 0
    private var steps: Int = 0
    private var callDepth: Int = 0
    private var collectionItems: Int = 0
    private val outputLines: MutableList<String> = ArrayList()
    private var outputChars: Int = 0

    fun step(line: Int) {{
        steps += 1
        if (steps > maxSteps) {{
            throw DplRuntimeException(
                "Execution step limit ($maxSteps) exceeded.",
                line, 1, "STEP_LIMIT",
                "Check for infinite loops or reduce workload size."
            )
        }}
    }}

    fun readTemp(frame: DplFrame, name: String, line: Int): Any? {{
        if (!frame.temps.containsKey(name)) {{
            throw DplRuntimeException("Uninitialized IR register '$name'.", line, 1, "UNINIT_TEMP")
        }}
        return frame.temps[name]
    }}

    fun getVar(frame: DplFrame, name: String, line: Int): Any? {{
        var cur: DplFrame? = frame
        while (cur != null) {{
            if (cur.locals.containsKey(name)) return cur.locals[name]
            cur = cur.parent
        }}
        throw DplRuntimeException("Undeclared variable '$name'.", line, 1, "UNDECLARED_VAR")
    }}

    fun setVar(frame: DplFrame, name: String, value: Any?, line: Int) {{
        var cur: DplFrame? = frame
        while (cur != null) {{
            if (cur.locals.containsKey(name)) {{
                cur.locals[name] = value
                return
            }}
            cur = cur.parent
        }}
        throw DplRuntimeException("Undeclared variable '$name'.", line, 1, "UNDECLARED_VAR")
    }}

    fun saveRangeVar(frame: DplFrame, name: String) {{
        val existed = frame.locals.containsKey(name)
        val oldVal = frame.locals[name]
        frame.savedRangeVars.getOrPut(name) {{ ArrayDeque() }}.addLast(existed to oldVal)
    }}

    fun restoreRangeVar(frame: DplFrame, name: String) {{
        val stack = frame.savedRangeVars[name] ?: return
        if (stack.isEmpty()) return
        val (existed, oldVal) = stack.removeLast()
        if (existed) frame.locals[name] = oldVal else frame.locals.remove(name)
    }}

    private fun asNum(value: Any?): Double? = when (value) {{
        is Double -> if (value.isFinite()) value else null
        is Number -> value.toDouble().takeIf {{ it.isFinite() }}
        else -> null
    }}

    private fun isWhole(value: Double): Boolean = value.isFinite() && value == truncate(value)

    private fun normZero(v: Double): Double = if (v == 0.0) 0.0 else v

    fun typeName(value: Any?): String = when (value) {{
        null -> "NULL"
        is Boolean -> "BOOLEAN"
        is Number -> "NUMBER"
        is String -> "STRING"
        is MutableList<*> -> "LIST"
        is MutableMap<*, *> -> "MAP"
        is DplClosure -> "FUNCTION"
        else -> "UNKNOWN"
    }}

    fun formatValue(value: Any?): String = when (value) {{
        null -> "NULL"
        is Boolean -> if (value) "TRUE" else "FALSE"
        is Number -> {{
            val d = normZero(value.toDouble())
            if (isWhole(d) && abs(d) < 9.0e15) d.toLong().toString() else d.toString()
        }}
        is MutableList<*> -> "[" + value.joinToString(", ") {{ formatValue(it) }} + "]"
        is MutableMap<*, *> -> "{{" + value.entries.joinToString(", ") {{ (k, v) -> "$k: ${{formatValue(v)}}" }} + "}}"
        else -> value.toString()
    }}

    fun isTruthy(value: Any?): Boolean = when (value) {{
        null -> false
        is Boolean -> value
        is Number -> value.toDouble() != 0.0
        is String -> value.isNotEmpty()
        is Collection<*> -> value.isNotEmpty()
        is Map<*, *> -> value.isNotEmpty()
        else -> true
    }}

    fun validateRepeatCount(rawCount: Any?, line: Int) {{
        val n = asNum(rawCount) ?: throw DplRuntimeException("REPEAT count must be a NUMBER.", line, 1, "TYPE_ERROR")
        if (!isWhole(n)) throw DplRuntimeException("REPEAT count must be a whole integer.", line, 1, "TYPE_ERROR")
        val count = n.toLong()
        if (count < 0) throw DplRuntimeException("REPEAT count cannot be negative ($count).", line, 1, "VALUE_ERROR")
        if (count > maxLoopIterations) throw DplRuntimeException("REPEAT count exceeds limit ($maxLoopIterations).", line, 1, "LOOP_LIMIT")
    }}

    fun validateRangeBounds(frame: DplFrame, varName: String, endVal: Any?, line: Int) {{
        val s = asNum(frame.locals[varName])
        val e = asNum(endVal)
        if (s == null || e == null) {{
            throw DplRuntimeException("REPEAT range bounds must be NUMBER values.", line, 1, "TYPE_ERROR")
        }}
        val si = truncate(s).toLong()
        val ei = truncate(e).toLong()
        frame.locals[varName] = si.toDouble()
        val total = if (ei >= si) (ei - si + 1) else 0
        if (total > maxLoopIterations) {{
            throw DplRuntimeException("REPEAT range exceeds limit ($maxLoopIterations).", line, 1, "LOOP_LIMIT")
        }}
    }}

    fun checkLoopBackedge(frame: DplFrame, headerIp: Int, line: Int) {{
        val next = (frame.loopCounts[headerIp] ?: 0) + 1
        frame.loopCounts[headerIp] = next
        if (next > maxLoopIterations) {{
            throw DplRuntimeException("Loop exceeded limit of $maxLoopIterations iterations.", line, 1, "LOOP_LIMIT")
        }}
    }}

    private fun requireNums(sym: String, l: Any?, r: Any?, line: Int): Pair<Double, Double> {{
        val ln = asNum(l)
        val rn = asNum(r)
        if (ln == null || rn == null) {{
            throw DplRuntimeException("Operator '$sym' requires NUMBER operands.", line, 1, "TYPE_ERROR")
        }}
        return ln to rn
    }}

    fun add(l: Any?, r: Any?, line: Int): Any {{
        val ln = asNum(l)
        val rn = asNum(r)
        if (ln != null && rn != null) return normZero(ln + rn)
        if (l is String || r is String) {{
            val out = formatValue(l) + formatValue(r)
            if (out.length > maxStringLen) throw DplRuntimeException("String length limit exceeded.", line, 1, "STRING_LIMIT")
            return out
        }}
        throw DplRuntimeException("Operator '+' cannot combine ${{typeName(l)}} and ${{typeName(r)}}.", line, 1, "TYPE_ERROR")
    }}

    fun sub(l: Any?, r: Any?, line: Int): Double {{
        val (a, b) = requireNums("-", l, r, line)
        return normZero(a - b)
    }}

    fun mul(l: Any?, r: Any?, line: Int): Double {{
        val (a, b) = requireNums("*", l, r, line)
        return normZero(a * b)
    }}

    fun div(l: Any?, r: Any?, line: Int): Double {{
        val (a, b) = requireNums("/", l, r, line)
        if (b == 0.0) throw DplRuntimeException("Division by zero.", line, 1, "DIVISION_BY_ZERO", "Guard with IF divisor != 0.")
        return normZero(a / b)
    }}

    fun mod(l: Any?, r: Any?, line: Int): Double {{
        val (a, b) = requireNums("%", l, r, line)
        if (b == 0.0) throw DplRuntimeException("Modulo by zero.", line, 1, "MODULO_BY_ZERO")
        return normZero(((a % b) + b) % b)
    }}

    fun eq(l: Any?, r: Any?): Boolean {{
        val ln = asNum(l)
        val rn = asNum(r)
        if (ln != null && rn != null) return ln == rn
        return typeName(l) == typeName(r) && l == r
    }}

    fun cmp(sym: String, l: Any?, r: Any?, line: Int): Boolean {{
        val ln = asNum(l)
        val rn = asNum(r)
        if (ln != null && rn != null) {{
            return when (sym) {{
                "<" -> ln < rn
                "<=" -> ln <= rn
                ">" -> ln > rn
                else -> ln >= rn
            }}
        }}
        if (l is String && r is String) {{
            return when (sym) {{
                "<" -> l < r
                "<=" -> l <= r
                ">" -> l > r
                else -> l >= r
            }}
        }}
        throw DplRuntimeException("Operator '$sym' cannot compare ${{typeName(l)}} and ${{typeName(r)}}.", line, 1, "TYPE_ERROR")
    }}

    fun neg(v: Any?, line: Int): Double {{
        val n = asNum(v) ?: throw DplRuntimeException("Unary '-' requires a NUMBER operand.", line, 1, "TYPE_ERROR")
        return normZero(-n)
    }}

    private fun chargeItems(count: Int, line: Int) {{
        collectionItems += count
        if (collectionItems > maxCollectionItems) {{
            throw DplRuntimeException("Collection memory limit ($maxCollectionItems items) exceeded.", line, 1, "MEMORY_LIMIT")
        }}
    }}

    fun makeList(items: List<Any?>, line: Int): MutableList<Any?> {{
        if (items.isNotEmpty()) chargeItems(items.size, line)
        return items.toMutableList()
    }}

    fun makeMap(flatPairs: List<Any?>, line: Int): MutableMap<String, Any?> {{
        val map = LinkedHashMap<String, Any?>()
        val count = flatPairs.size / 2
        if (count > 0) chargeItems(count, line)
        var i = 0
        while (i + 1 < flatPairs.size) {{
            map[formatValue(flatPairs[i])] = flatPairs[i + 1]
            i += 2
        }}
        return map
    }}

    @Suppress("UNCHECKED_CAST")
    fun indexGet(target: Any?, idx: Any?, line: Int): Any? = when (target) {{
        is MutableList<*> -> {{
            val n = asNum(idx)?.takeIf {{ isWhole(it) }}
                ?: throw DplRuntimeException("LIST index must be an integer.", line, 1, "INDEX_ERROR")
            val i = n.toInt()
            if (i < 0 || i >= target.size) throw DplRuntimeException("LIST index $i out of bounds.", line, 1, "INDEX_ERROR")
            target[i]
        }}
        is MutableMap<*, *> -> (target as MutableMap<String, Any?>)[formatValue(idx)]
        is String -> {{
            val n = asNum(idx)?.takeIf {{ isWhole(it) }}
                ?: throw DplRuntimeException("STRING index must be an integer.", line, 1, "INDEX_ERROR")
            val i = n.toInt()
            if (i in target.indices) target[i].toString() else ""
        }}
        else -> throw DplRuntimeException("Cannot index into ${{typeName(target)}}.", line, 1, "TYPE_ERROR")
    }}

    @Suppress("UNCHECKED_CAST")
    fun indexSet(target: Any?, idx: Any?, value: Any?, line: Int) {{
        when (target) {{
            is MutableList<*> -> {{
                val list = target as MutableList<Any?>
                val n = asNum(idx)?.takeIf {{ isWhole(it) }}
                    ?: throw DplRuntimeException("LIST index must be an integer.", line, 1, "INDEX_ERROR")
                val i = n.toInt()
                if (i < 0 || i >= list.size) throw DplRuntimeException("LIST index $i out of bounds.", line, 1, "INDEX_ERROR")
                list[i] = value
            }}
            is MutableMap<*, *> -> {{
                val map = target as MutableMap<String, Any?>
                val k = formatValue(idx)
                if (!map.containsKey(k)) chargeItems(1, line)
                map[k] = value
            }}
            else -> throw DplRuntimeException("Cannot assign by index on ${{typeName(target)}}.", line, 1, "TYPE_ERROR")
        }}
    }}

    private fun emitOutput(text: String, line: Int) {{
        if (outputLines.size >= maxOutputLines) throw DplRuntimeException("Output line limit exceeded.", line, 1, "OUTPUT_LIMIT")
        outputChars += text.length
        if (outputChars > maxOutputChars) throw DplRuntimeException("Output size limit exceeded.", line, 1, "OUTPUT_LIMIT")
        outputLines.add(text)
        onPrint?.invoke(text)
    }}

    fun print(values: List<Any?>, line: Int) {{
        emitOutput(values.joinToString(" ") {{ formatValue(it) }}, line)
    }}

    fun readInput(promptVal: Any?, line: Int): String {{
        if (promptVal != null) emitOutput(formatValue(promptVal), line)
        if (inputIndex < inputQueue.size) {{
            val raw = inputQueue[inputIndex++]
            return raw.take(maxStringLen)
        }}
        throw DplRuntimeException(
            "Program requested INPUT, but no input value was provided.",
            line, 1, "MISSING_INPUT",
            "Enter one line per INPUT statement before tapping Run."
        )
    }}

    private fun bankersRound(value: Double, digits: Int): Double =
        normZero(BigDecimal.valueOf(value).setScale(digits, RoundingMode.HALF_EVEN).toDouble())

    private fun gcdInt(a: Long, b: Long): Long {{
        var x = abs(a)
        var y = abs(b)
        while (y != 0L) {{
            val t = x % y
            x = y
            y = t
        }}
        return x
    }}

    @Suppress("UNCHECKED_CAST")
    fun call(frame: DplFrame, name: String, args: List<Any?>, line: Int): Any? {{
        if (name.contains('.')) return callStdlib(name, args, line)
        when (name) {{
            "LEN" -> return when (val v = args[0]) {{
                is String -> v.length.toDouble()
                is Collection<*> -> v.size.toDouble()
                is Map<*, *> -> v.size.toDouble()
                else -> throw DplRuntimeException("LEN() expects STRING, LIST, or MAP.", line, 1, "TYPE_ERROR")
            }}
            "PUSH" -> {{
                val list = args[0] as? MutableList<Any?> ?: throw DplRuntimeException("PUSH() expects a LIST.", line, 1, "TYPE_ERROR")
                chargeItems(1, line)
                list.add(args[1])
                return list.size.toDouble()
            }}
            "POP" -> {{
                val list = args[0] as? MutableList<Any?> ?: throw DplRuntimeException("POP() expects a LIST.", line, 1, "TYPE_ERROR")
                if (list.isEmpty()) throw DplRuntimeException("POP() called on an empty LIST.", line, 1, "INDEX_ERROR")
                return list.removeAt(list.lastIndex)
            }}
            "KEYS" -> {{
                val map = args[0] as? MutableMap<String, Any?> ?: throw DplRuntimeException("KEYS() expects a MAP.", line, 1, "TYPE_ERROR")
                return map.keys.toMutableList()
            }}
            "HAS" -> {{
                val map = args[0] as? MutableMap<String, Any?> ?: throw DplRuntimeException("HAS() expects a MAP.", line, 1, "TYPE_ERROR")
                return map.containsKey(formatValue(args[1]))
            }}
            "CHAR_AT" -> {{
                val s = args[0] as? String ?: throw DplRuntimeException("CHAR_AT() expects (STRING, NUMBER).", line, 1, "TYPE_ERROR")
                val i = asNum(args[1])?.toInt() ?: throw DplRuntimeException("CHAR_AT() expects (STRING, NUMBER).", line, 1, "TYPE_ERROR")
                return if (i in s.indices) s[i].toString() else ""
            }}
            "SUBSTR" -> {{
                val s = args[0] as? String ?: throw DplRuntimeException("SUBSTR() expects (STRING, NUMBER, NUMBER).", line, 1, "TYPE_ERROR")
                val a = max(0, (asNum(args[1]) ?: throw DplRuntimeException("SUBSTR() expects NUMBER.", line, 1, "TYPE_ERROR")).toInt())
                val b = max(0, (asNum(args[2]) ?: throw DplRuntimeException("SUBSTR() expects NUMBER.", line, 1, "TYPE_ERROR")).toInt())
                return if (b <= a || a >= s.length) "" else s.substring(a, min(b, s.length))
            }}
            "STR_FIND" -> {{
                val s = args[0] as? String ?: throw DplRuntimeException("STR_FIND() expects (STRING, STRING).", line, 1, "TYPE_ERROR")
                val sub = args[1] as? String ?: throw DplRuntimeException("STR_FIND() expects (STRING, STRING).", line, 1, "TYPE_ERROR")
                return s.indexOf(sub).toDouble()
            }}
            "JOIN" -> {{
                val list = args[0] as? MutableList<*> ?: throw DplRuntimeException("JOIN() expects (LIST, STRING).", line, 1, "TYPE_ERROR")
                val sep = args[1] as? String ?: throw DplRuntimeException("JOIN() expects (LIST, STRING).", line, 1, "TYPE_ERROR")
                return list.joinToString(sep) {{ formatValue(it) }}
            }}
            "SPLIT" -> {{
                val s = args[0] as? String ?: throw DplRuntimeException("SPLIT() expects (STRING, STRING).", line, 1, "TYPE_ERROR")
                val sep = args[1] as? String ?: throw DplRuntimeException("SPLIT() expects (STRING, STRING).", line, 1, "TYPE_ERROR")
                return if (sep.isEmpty()) s.map {{ it.toString() }}.toMutableList() else s.split(sep).toMutableList()
            }}
            "IS_ALPHA" -> return (args[0] as? String)?.let {{ it.isNotEmpty() && it.all(Char::isLetter) }} ?: false
            "IS_DIGIT" -> return (args[0] as? String)?.let {{ it.isNotEmpty() && it.all(Char::isDigit) }} ?: false
            "IS_ALNUM" -> return (args[0] as? String)?.let {{ it.isNotEmpty() && it.all(Char::isLetterOrDigit) }} ?: false
            "ORD" -> {{
                val s = args[0] as? String ?: throw DplRuntimeException("ORD() expects single-char STRING.", line, 1, "TYPE_ERROR")
                if (s.length != 1) throw DplRuntimeException("ORD() expects single-char STRING.", line, 1, "TYPE_ERROR")
                return s[0].code.toDouble()
            }}
            "CHR" -> {{
                val n = asNum(args[0])?.toInt() ?: throw DplRuntimeException("CHR() expects NUMBER.", line, 1, "TYPE_ERROR")
                return String(Character.toChars(n))
            }}
            "JSON_STR" -> return toJsonLiteral(args[0])
            "TO_NUM" -> return toNum(args[0], line)
            "TO_STR" -> return formatValue(args[0])
            "TYPE" -> return typeName(args[0])
            "ABS" -> return normZero(abs(asNum(args[0]) ?: throw DplRuntimeException("ABS() expects NUMBER.", line, 1, "TYPE_ERROR")))
            "ROUND" -> {{
                val v = asNum(args[0]) ?: throw DplRuntimeException("ROUND() expects NUMBER.", line, 1, "TYPE_ERROR")
                val d = if (args.size == 2) (asNum(args[1]) ?: throw DplRuntimeException("ROUND() precision must be NUMBER.", line, 1, "TYPE_ERROR")).toInt() else 0
                return bankersRound(v, d)
            }}
        }}

        val fnObj = getVar(frame, name, line) as? DplClosure
            ?: throw DplRuntimeException("'$name' is not callable.", line, 1, "TYPE_ERROR")
        if (args.size != fnObj.params.size) {{
            throw DplRuntimeException("Function '$name' expects ${{fnObj.params.size}} argument(s), got ${{args.size}}.", line, 1, "ARITY_ERROR")
        }}
        if (callDepth >= maxCallDepth) {{
            throw DplRuntimeException("Maximum call stack depth ($maxCallDepth) exceeded.", line, 1, "STACK_OVERFLOW")
        }}
        callDepth += 1
        return try {{
            val callFrame = DplFrame(name, fnObj.parent)
            for (i in fnObj.params.indices) callFrame.locals[fnObj.params[i]] = args[i]
            fnObj.body(this, callFrame)
        }} finally {{
            callDepth -= 1
        }}
    }}

    private fun toNum(v: Any?, line: Int): Double = when (v) {{
        is Number -> normZero(v.toDouble())
        is Boolean -> if (v) 1.0 else 0.0
        is String -> v.trim().toDoubleOrNull()?.takeIf {{ it.isFinite() }}
            ?: throw DplRuntimeException("TO_NUM() could not convert '$v' to NUMBER.", line, 1, "VALUE_ERROR")
        else -> throw DplRuntimeException("TO_NUM() cannot convert ${{typeName(v)}}.", line, 1, "TYPE_ERROR")
    }}

    private fun toJsonLiteral(v: Any?): String = when (v) {{
        null -> "null"
        is Boolean -> if (v) "true" else "false"
        is Number -> formatValue(v)
        is String -> buildString {{
            append('"')
            for (c in v) {{
                when (c) {{
                    '\\\\' -> append("\\\\\\\\")
                    '"' -> append("\\\\\\"")
                    '\\n' -> append("\\\\n")
                    '\\r' -> append("\\\\r")
                    '\\t' -> append("\\\\t")
                    else -> append(c)
                }}
            }}
            append('"')
        }}
        is List<*> -> "[" + v.joinToString(",") {{ toJsonLiteral(it) }} + "]"
        is Map<*, *> -> "{{" + v.entries.joinToString(",") {{ (k, value) -> "${{toJsonLiteral(k.toString())}}:${{toJsonLiteral(value)}}" }} + "}}"
        else -> toJsonLiteral(v.toString())
    }}

    private fun callStdlib(callee: String, args: List<Any?>, line: Int): Any? {{
        val parts = callee.split('.', limit = 2)
        val mod = parts[0]
        val fn = parts[1]
        fun str(i: Int) = args[i] as? String ?: throw DplRuntimeException("$callee() expects STRING.", line, 1, "TYPE_ERROR")
        fun num(i: Int) = asNum(args[i]) ?: throw DplRuntimeException("$callee() expects NUMBER.", line, 1, "TYPE_ERROR")

        return when (mod) {{
            "STRING" -> when (fn) {{
                "UPPER" -> str(0).uppercase()
                "LOWER" -> str(0).lowercase()
                "TRIM" -> str(0).trim()
                "CONTAINS" -> str(0).contains(str(1))
                "STARTS_WITH" -> str(0).startsWith(str(1))
                "ENDS_WITH" -> str(0).endsWith(str(1))
                "REPLACE" -> str(0).replace(str(1), str(2))
                "SPLIT" -> if (str(1).isEmpty()) str(0).map {{ it.toString() }}.toMutableList() else str(0).split(str(1)).toMutableList()
                "JOIN" -> (args[0] as? List<*> ?: throw DplRuntimeException("STRING.JOIN() expects LIST.", line, 1, "TYPE_ERROR")).joinToString(str(1)) {{ formatValue(it) }}
                "SUBSTR" -> {{
                    val s = str(0)
                    val a = max(0, num(1).toInt())
                    val b = max(0, num(2).toInt())
                    if (b <= a || a >= s.length) "" else s.substring(a, min(b, s.length))
                }}
                "LEN" -> str(0).length.toDouble()
                "REPEAT" -> {{
                    val c = num(1).toInt()
                    if (c < 0 || str(0).length * c > maxStringLen) throw DplRuntimeException("STRING.REPEAT() invalid count.", line, 1, "STRING_LIMIT")
                    str(0).repeat(c)
                }}
                "REVERSE" -> str(0).reversed()
                "INDEX_OF" -> str(0).indexOf(str(1)).toDouble()
                else -> throw DplRuntimeException("Unsupported stdlib call $callee.", line, 1, "UNSUPPORTED_STDLIB")
            }}
            "NUMBER" -> when (fn) {{
                "PARSE" -> toNum(args[0], line)
                "IS_INT" -> asNum(args[0])?.let {{ isWhole(it) }} ?: false
                "IS_FLOAT" -> asNum(args[0])?.let {{ !isWhole(it) }} ?: false
                "IS_EVEN" -> {{ val n = num(0); isWhole(n) && n.toLong() % 2L == 0L }}
                "IS_ODD" -> {{ val n = num(0); isWhole(n) && abs(n.toLong() % 2L) == 1L }}
                "IS_FINITE" -> asNum(args[0]) != null
                "CLAMP" -> {{ val lo = num(1); val hi = num(2); if (lo > hi) throw DplRuntimeException("min > max", line, 1, "VALUE_ERROR"); min(max(num(0), lo), hi) }}
                "TO_INT" -> normZero(truncate(num(0)))
                "TO_FLOAT" -> normZero(num(0))
                "TO_FIXED" -> BigDecimal.valueOf(num(0)).setScale(num(1).toInt().coerceIn(0, 12), RoundingMode.HALF_EVEN).toPlainString()
                else -> throw DplRuntimeException("Unsupported stdlib call $callee.", line, 1, "UNSUPPORTED_STDLIB")
            }}
            "BOOLEAN" -> when (fn) {{
                "PARSE" -> when (val v = args[0]) {{
                    is Boolean -> v
                    is String -> when (v.trim().lowercase()) {{
                        "true", "1" -> true
                        "false", "0" -> false
                        else -> throw DplRuntimeException("BOOLEAN.PARSE() invalid value.", line, 1, "VALUE_ERROR")
                    }}
                    else -> throw DplRuntimeException("BOOLEAN.PARSE() invalid value.", line, 1, "VALUE_ERROR")
                }}
                "TO_BOOL" -> isTruthy(args[0])
                "AND" -> isTruthy(args[0]) && isTruthy(args[1])
                "OR" -> isTruthy(args[0]) || isTruthy(args[1])
                "NOT" -> !isTruthy(args[0])
                "XOR" -> isTruthy(args[0]) != isTruthy(args[1])
                "TO_INT" -> if (args[0] as? Boolean ?: throw DplRuntimeException("BOOLEAN.TO_INT() expects BOOLEAN.", line, 1, "TYPE_ERROR")) 1.0 else 0.0
                else -> throw DplRuntimeException("Unsupported stdlib call $callee.", line, 1, "UNSUPPORTED_STDLIB")
            }}
            "MATH" -> when (fn) {{
                "PI" -> Math.PI
                "E" -> Math.E
                "ABS" -> normZero(abs(num(0)))
                "MIN" -> min(num(0), num(1))
                "MAX" -> max(num(0), num(1))
                "FLOOR" -> normZero(floor(num(0)))
                "CEIL" -> normZero(ceil(num(0)))
                "ROUND" -> bankersRound(num(0), if (args.size == 2) num(1).toInt() else 0)
                "SQRT" -> {{ val v = num(0); if (v < 0) throw DplRuntimeException("MATH.SQRT() domain error.", line, 1, "MATH_ERROR"); sqrt(v) }}
                "POW" -> num(0).pow(num(1))
                "SIN" -> sin(num(0))
                "COS" -> cos(num(0))
                "TAN" -> tan(num(0))
                "LOG" -> {{ val v = num(0); if (v <= 0) throw DplRuntimeException("MATH.LOG() domain error.", line, 1, "MATH_ERROR"); ln(v) }}
                "SIGN" -> {{ val v = num(0); if (v > 0) 1.0 else if (v < 0) -1.0 else 0.0 }}
                "GCD" -> gcdInt(num(0).toLong(), num(1).toLong()).toDouble()
                else -> throw DplRuntimeException("Unsupported stdlib call $callee.", line, 1, "UNSUPPORTED_STDLIB")
            }}
            else -> throw DplRuntimeException("Unsupported stdlib module $mod.", line, 1, "UNSUPPORTED_STDLIB")
        }}
    }}

    fun snapshot(meta: DplAppMeta, rootFrame: DplFrame): DplExecutionResult {{
        val vars = rootFrame.locals.entries
            .filter {{ it.value !is DplClosure }}
            .map {{ (k, v) -> DplVariableSnapshot(k, typeName(v), formatValue(v)) }}
        return DplExecutionResult(
            appName = meta.appName,
            dplVersion = meta.dplVersion,
            output = outputLines.toList(),
            steps = steps,
            inputsConsumed = inputIndex,
            variables = vars,
        )
    }}
}}
"""

    # ------------------------------------------------------------------
    # Jetpack Compose UI, Navigation, and MainActivity
    # ------------------------------------------------------------------

    def _emit_theme_kt(self) -> str:
        return f"""package {self.package_id}.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

private val DolphinDarkColors = darkColorScheme(
    primary = Color(0xFF38BDF8),
    onPrimary = Color(0xFF07111A),
    secondary = Color(0xFF34D399),
    background = Color(0xFF0B0E14),
    surface = Color(0xFF111620),
    surfaceVariant = Color(0xFF192231),
    onBackground = Color(0xFFE6EDF3),
    onSurface = Color(0xFFE6EDF3),
    error = Color(0xFFFB7185),
)

@Composable
fun DolphinTheme(content: @Composable () -> Unit) {{
    MaterialTheme(
        colorScheme = DolphinDarkColors,
        content = content,
    )
}}
"""

    def _emit_components_kt(self) -> str:
        return f"""package {self.package_id}.ui.components

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import {self.package_id}.runtime.DplRuntimeException
import {self.package_id}.runtime.DplVariableSnapshot

@Composable
fun DplCard(
    title: String,
    modifier: Modifier = Modifier,
    content: @Composable ColumnScope.() -> Unit,
) {{
    Card(
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(10.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        border = BorderStroke(1.dp, Color(0xFF1F2735)),
    ) {{
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {{
            Text(
                text = title,
                style = MaterialTheme.typography.labelLarge,
                color = Color(0xFF8B98AC),
            )
            content()
        }}
    }}
}}

@Composable
fun DplPrimaryButton(label: String, onClick: () -> Unit, enabled: Boolean = true) {{
    Button(onClick = onClick, enabled = enabled, shape = RoundedCornerShape(8.dp)) {{
        Text(text = label, fontWeight = FontWeight.SemiBold)
    }}
}}

@Composable
fun DplSecondaryButton(label: String, onClick: () -> Unit) {{
    OutlinedButton(onClick = onClick, shape = RoundedCornerShape(8.dp)) {{
        Text(text = label)
    }}
}}

@Composable
fun DplConsoleOutput(lines: List<String>) {{
    if (lines.isEmpty()) {{
        Text(
            text = "No printed output yet.",
            fontFamily = FontFamily.Monospace,
            fontSize = 13.sp,
            color = Color(0xFF6E7A8E),
        )
    }} else {{
        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {{
            lines.forEach {{ line ->
                Text(
                    text = line,
                    fontFamily = FontFamily.Monospace,
                    fontSize = 13.sp,
                    color = MaterialTheme.colorScheme.onSurface,
                )
            }}
        }}
    }}
}}

@Composable
fun DplErrorBanner(error: DplRuntimeException) {{
    Card(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(10.dp),
        colors = CardDefaults.cardColors(containerColor = Color(0x26FB7185)),
        border = BorderStroke(1.dp, Color(0x66FB7185)),
    ) {{
        Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {{
            Text(
                text = "Runtime error · ${{error.code}} · Line ${{error.line}}, Col ${{error.column}}",
                fontFamily = FontFamily.Monospace,
                fontSize = 12.sp,
                color = MaterialTheme.colorScheme.error,
                fontWeight = FontWeight.SemiBold,
            )
            Text(text = error.message ?: "Unexpected runtime error.", fontSize = 14.sp)
            error.hint?.let {{
                Text(text = "Hint: $it", fontSize = 12.sp, color = Color(0xFF9BA7B8))
            }}
        }}
    }}
}}

@Composable
fun DplVariablesTable(variables: List<DplVariableSnapshot>) {{
    if (variables.isEmpty()) {{
        Text(
            text = "No top-level START variables recorded.",
            fontSize = 13.sp,
            color = Color(0xFF6E7A8E),
        )
        return
    }}
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {{
        variables.forEach {{ v ->
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {{
                Text(text = v.name, fontFamily = FontFamily.Monospace, fontSize = 13.sp)
                Text(text = v.type, fontFamily = FontFamily.Monospace, fontSize = 12.sp, color = MaterialTheme.colorScheme.primary)
                Text(text = v.value, fontFamily = FontFamily.Monospace, fontSize = 13.sp, color = MaterialTheme.colorScheme.secondary)
            }}
        }}
    }}
}}
"""

    def _emit_home_screen_kt(self) -> str:
        return f"""package {self.package_id}.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import {self.package_id}.program.DplProgram
import {self.package_id}.runtime.DplExecutionResult
import {self.package_id}.runtime.DplRuntimeException
import {self.package_id}.ui.components.DplCard
import {self.package_id}.ui.components.DplConsoleOutput
import {self.package_id}.ui.components.DplErrorBanner
import {self.package_id}.ui.components.DplPrimaryButton
import {self.package_id}.ui.components.DplSecondaryButton

@Composable
fun HomeScreen(
    inputText: String,
    onInputChange: (String) -> Unit,
    result: DplExecutionResult?,
    error: DplRuntimeException?,
    onRun: () -> Unit,
    onClear: () -> Unit,
) {{
    val meta = DplProgram.meta
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {{
        Text(text = meta.appName, style = MaterialTheme.typography.headlineSmall)
        Text(
            text = "${{meta.packageId}} · DPL ${{meta.dplVersion}} · ${{meta.irInstructionCount}} IR instructions",
            fontFamily = FontFamily.Monospace,
            fontSize = 12.sp,
            color = Color(0xFF8B98AC),
        )

        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {{
            DplPrimaryButton(label = "Run Program", onClick = onRun)
            DplSecondaryButton(label = "Clear", onClick = onClear)
        }}

        if (meta.usesInput) {{
            DplCard(title = "Program Input (one line per INPUT)") {{
                OutlinedTextField(
                    value = inputText,
                    onValueChange = onInputChange,
                    modifier = Modifier.fillMaxWidth(),
                    minLines = 2,
                    placeholder = {{ Text("Enter one value per line...") }},
                )
            }}
        }}

        error?.let {{ DplErrorBanner(it) }}

        DplCard(
            title = if (result != null) "Output (${{result.steps}} steps)" else "Output"
        ) {{
            DplConsoleOutput(lines = result?.output ?: emptyList())
        }}
    }}
}}
"""

    def _emit_variables_screen_kt(self) -> str:
        return f"""package {self.package_id}.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import {self.package_id}.runtime.DplExecutionResult
import {self.package_id}.ui.components.DplCard
import {self.package_id}.ui.components.DplVariablesTable

@Composable
fun VariablesScreen(result: DplExecutionResult?) {{
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {{
        Text(text = "Variables", style = MaterialTheme.typography.headlineSmall)
        DplCard(title = "Top-level START Variables") {{
            DplVariablesTable(variables = result?.variables ?: emptyList())
        }}
    }}
}}
"""

    def _emit_capabilities_screen_kt(self) -> str:
        has_cam = "camera" in self.permissions
        has_loc = "location" in self.permissions
        has_bt = "bluetooth" in self.permissions

        extra_imports: List[str] = []
        if has_cam:
            extra_imports.append(f"import {self.package_id}.capabilities.CameraCapability")
        if has_loc:
            extra_imports.append(f"import {self.package_id}.capabilities.LocationCapability")
        if has_bt:
            extra_imports.append(f"import {self.package_id}.capabilities.BluetoothCapability")
        if self.include_firebase:
            extra_imports.append(f"import {self.package_id}.firebase.FirebaseConfig")
        imports_block = ("\n" + "\n".join(extra_imports)) if extra_imports else ""

        cards: List[str] = []
        if has_cam:
            cards.append("""        DplCard(title = "Camera Capability") {
            var camGranted by remember { mutableStateOf(CameraCapability.hasPermission(context)) }
            val camLauncher = rememberLauncherForActivityResult(
                ActivityResultContracts.RequestPermission()
            ) { granted -> camGranted = granted }
            Text(text = if (camGranted) "CAMERA permission granted." else "CAMERA permission not yet granted.")
            if (!camGranted) {
                DplPrimaryButton(
                    label = "Request Camera Permission",
                    onClick = { camLauncher.launch(CameraCapability.REQUIRED_PERMISSION) }
                )
            }
        }""")
        if has_loc:
            cards.append("""        DplCard(title = "GPS / Location Capability") {
            var locStatus by remember { mutableStateOf(LocationCapability.statusSummary(context)) }
            val locLauncher = rememberLauncherForActivityResult(
                ActivityResultContracts.RequestMultiplePermissions()
            ) { locStatus = LocationCapability.statusSummary(context) }
            Text(text = locStatus)
            DplPrimaryButton(
                label = "Request Location Permission",
                onClick = { locLauncher.launch(LocationCapability.REQUIRED_PERMISSIONS) }
            )
        }""")
        if has_bt:
            cards.append("""        DplCard(title = "Bluetooth Capability") {
            var btStatus by remember { mutableStateOf(BluetoothCapability.statusSummary(context)) }
            val btLauncher = rememberLauncherForActivityResult(
                ActivityResultContracts.RequestMultiplePermissions()
            ) { btStatus = BluetoothCapability.statusSummary(context) }
            Text(text = btStatus)
            if (BluetoothCapability.requiredRuntimePermissions().isNotEmpty()) {
                DplPrimaryButton(
                    label = "Request Bluetooth Permission",
                    onClick = { btLauncher.launch(BluetoothCapability.requiredRuntimePermissions()) }
                )
            }
        }""")
        if self.include_firebase:
            cards.append("""        DplCard(title = "Firebase Configuration") {
            Text(text = FirebaseConfig.statusSummary(context))
        }""")

        cards_block = "\n\n".join(cards) if cards else """        DplCard(title = "No Hardware Capabilities Enabled") {
            Text(text = "This app requests zero runtime hardware permissions.")
        }"""

        needs_launcher = has_cam or has_loc or has_bt
        launcher_imports = (
            "\nimport androidx.activity.compose.rememberLauncherForActivityResult"
            "\nimport androidx.activity.result.contract.ActivityResultContracts"
            "\nimport androidx.compose.runtime.getValue"
            "\nimport androidx.compose.runtime.mutableStateOf"
            "\nimport androidx.compose.runtime.remember"
            "\nimport androidx.compose.runtime.setValue"
            f"\nimport {self.package_id}.ui.components.DplPrimaryButton"
            if needs_launcher
            else ""
        )

        return f"""package {self.package_id}.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp{launcher_imports}
import {self.package_id}.program.DplProgram
import {self.package_id}.ui.components.DplCard{imports_block}

@Composable
fun CapabilitiesScreen() {{
    val context = LocalContext.current
    val declared = DplProgram.meta.permissions
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {{
        Text(text = "Permissions & Capabilities", style = MaterialTheme.typography.headlineSmall)
        DplCard(title = "Declared Manifest Permissions") {{
            Text(
                text = if (declared.isEmpty()) "None" else declared.joinToString(", ")
            )
        }}

{cards_block}
    }}
}}
"""

    def _emit_nav_graph_kt(self) -> str:
        return f"""package {self.package_id}.ui.navigation

import androidx.compose.foundation.layout.padding
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import {self.package_id}.program.DplProgram
import {self.package_id}.runtime.DplExecutionResult
import {self.package_id}.runtime.DplRuntimeException
import {self.package_id}.ui.screens.CapabilitiesScreen
import {self.package_id}.ui.screens.HomeScreen
import {self.package_id}.ui.screens.VariablesScreen

private object Routes {{
    const val HOME = "home"
    const val VARIABLES = "variables"
    const val CAPABILITIES = "capabilities"
}}

@Composable
fun DplNavGraph() {{
    val navController = rememberNavController()
    val backStack by navController.currentBackStackEntryAsState()
    val currentRoute = backStack?.destination?.route ?: Routes.HOME

    var inputText by remember {{ mutableStateOf(DplProgram.meta.defaultInputs.joinToString("\\n")) }}
    var result by remember {{ mutableStateOf<DplExecutionResult?>(null) }}
    var error by remember {{ mutableStateOf<DplRuntimeException?>(null) }}

    fun executeProgram() {{
        error = null
        val lines = if (inputText.isNotEmpty()) inputText.lines() else emptyList()
        try {{
            result = DplProgram.run(inputs = lines)
        }} catch (e: DplRuntimeException) {{
            error = e
        }}
    }}

    LaunchedEffect(Unit) {{
        if (!DplProgram.meta.usesInput || DplProgram.meta.defaultInputs.isNotEmpty()) {{
            executeProgram()
        }}
    }}

    Scaffold(
        bottomBar = {{
            NavigationBar {{
                NavigationBarItem(
                    selected = currentRoute == Routes.HOME,
                    onClick = {{ navController.navigate(Routes.HOME) {{ launchSingleTop = true }} }},
                    icon = {{ Text("▶") }},
                    label = {{ Text("Console") }},
                )
                NavigationBarItem(
                    selected = currentRoute == Routes.VARIABLES,
                    onClick = {{ navController.navigate(Routes.VARIABLES) {{ launchSingleTop = true }} }},
                    icon = {{ Text("≡") }},
                    label = {{ Text("Variables") }},
                )
                NavigationBarItem(
                    selected = currentRoute == Routes.CAPABILITIES,
                    onClick = {{ navController.navigate(Routes.CAPABILITIES) {{ launchSingleTop = true }} }},
                    icon = {{ Text("⚙") }},
                    label = {{ Text("Permissions") }},
                )
            }}
        }}
    ) {{ innerPadding ->
        NavHost(
            navController = navController,
            startDestination = Routes.HOME,
            modifier = Modifier.padding(innerPadding),
        ) {{
            composable(Routes.HOME) {{
                HomeScreen(
                    inputText = inputText,
                    onInputChange = {{ inputText = it }},
                    result = result,
                    error = error,
                    onRun = ::executeProgram,
                    onClear = {{
                        result = null
                        error = null
                    }},
                )
            }}
            composable(Routes.VARIABLES) {{
                VariablesScreen(result = result)
            }}
            composable(Routes.CAPABILITIES) {{
                CapabilitiesScreen()
            }}
        }}
    }}
}}
"""

    def _emit_main_activity_kt(self) -> str:
        return f"""package {self.package_id}

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import {self.package_id}.ui.navigation.DplNavGraph
import {self.package_id}.ui.theme.DolphinTheme

class MainActivity : ComponentActivity() {{
    override fun onCreate(savedInstanceState: Bundle?) {{
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {{
            DolphinTheme {{
                DplNavGraph()
            }}
        }}
    }}
}}
"""

    # ------------------------------------------------------------------
    # Explicit Capability Modules (Camera, GPS, Bluetooth, Firebase)
    # ------------------------------------------------------------------

    def _emit_camera_capability_kt(self) -> str:
        return f"""package {self.package_id}.capabilities

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import androidx.core.content.ContextCompat

/** Permission-gated Camera capability generated by Dolphin AndroidBackend. */
object CameraCapability {{
    const val REQUIRED_PERMISSION: String = Manifest.permission.CAMERA

    fun hasHardware(context: Context): Boolean =
        context.packageManager.hasSystemFeature(PackageManager.FEATURE_CAMERA_ANY)

    fun hasPermission(context: Context): Boolean =
        ContextCompat.checkSelfPermission(context, REQUIRED_PERMISSION) ==
            PackageManager.PERMISSION_GRANTED
}}
"""

    def _emit_location_capability_kt(self) -> str:
        return f"""package {self.package_id}.capabilities

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.location.LocationManager
import androidx.core.content.ContextCompat

/** Permission-gated GPS / Location capability generated by Dolphin AndroidBackend. */
object LocationCapability {{
    val REQUIRED_PERMISSIONS: Array<String> = arrayOf(
        Manifest.permission.ACCESS_FINE_LOCATION,
        Manifest.permission.ACCESS_COARSE_LOCATION,
    )

    fun hasPermission(context: Context): Boolean =
        REQUIRED_PERMISSIONS.any {{ perm ->
            ContextCompat.checkSelfPermission(context, perm) == PackageManager.PERMISSION_GRANTED
        }}

    fun statusSummary(context: Context): String {{
        if (!hasPermission(context)) return "Location permission not yet granted."
        val lm = context.getSystemService(Context.LOCATION_SERVICE) as? LocationManager
            ?: return "Location service unavailable."
        val gpsOn = lm.isProviderEnabled(LocationManager.GPS_PROVIDER)
        return if (gpsOn) "Permission granted · GPS provider enabled." else "Permission granted · GPS provider disabled."
    }}
}}
"""

    def _emit_bluetooth_capability_kt(self) -> str:
        return f"""package {self.package_id}.capabilities

import android.Manifest
import android.bluetooth.BluetoothManager
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.content.ContextCompat

/** Permission-gated Bluetooth capability generated by Dolphin AndroidBackend. */
object BluetoothCapability {{
    fun requiredRuntimePermissions(): Array<String> =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {{
            arrayOf(
                Manifest.permission.BLUETOOTH_SCAN,
                Manifest.permission.BLUETOOTH_CONNECT,
            )
        }} else {{
            emptyArray()
        }}

    fun hasPermissions(context: Context): Boolean =
        requiredRuntimePermissions().all {{ perm ->
            ContextCompat.checkSelfPermission(context, perm) == PackageManager.PERMISSION_GRANTED
        }}

    fun statusSummary(context: Context): String {{
        if (!hasPermissions(context)) return "Bluetooth runtime permission not yet granted."
        val bm = context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
        val adapter = bm?.adapter ?: return "Bluetooth hardware unavailable."
        return if (adapter.isEnabled) "Permission granted · Bluetooth enabled." else "Permission granted · Bluetooth turned off."
    }}
}}
"""

    def _emit_firebase_config_kt(self) -> str:
        return f"""package {self.package_id}.firebase

import android.content.Context

/**
 * Safe Firebase configuration checker.
 * Place your real `google-services.json` into `app/google-services.json` (gitignored).
 * Never commit Firebase API keys or service-account credentials to source control.
 */
object FirebaseConfig {{
    fun isConfigured(context: Context): Boolean {{
        val resId = context.resources.getIdentifier("google_app_id", "string", context.packageName)
        return resId != 0
    }}

    fun statusSummary(context: Context): String =
        if (isConfigured(context)) {{
            "Firebase resource config detected via google-services.json."
        }} else {{
            "Not configured yet. Copy app/google-services.json.template -> app/google-services.json with values from Firebase Console."
        }}
}}
"""

    def _emit_google_services_template(self) -> str:
        template = {
            "project_info": {
                "project_number": "YOUR_FIREBASE_PROJECT_NUMBER",
                "project_id": "YOUR_FIREBASE_PROJECT_ID",
                "storage_bucket": "YOUR_FIREBASE_PROJECT_ID.appspot.com",
            },
            "client": [
                {
                    "client_info": {
                        "mobilesdk_app_id": "1:000000000000:android:0000000000000000",
                        "android_client_info": {
                            "package_name": self.package_id,
                        },
                    },
                    "oauth_client": [],
                    "api_key": [
                        {
                            "current_key": "REPLACE_WITH_KEY_FROM_FIREBASE_CONSOLE",
                        }
                    ],
                }
            ],
            "configuration_version": "1",
        }
        return json.dumps(template, indent=2) + "\n"

    def _emit_readme(self, app_name: str, program: VerifiedIRProgram) -> str:
        safe_name = app_name.replace("\r", "").replace("\n", " ")
        perms = ", ".join(self.permissions) if self.permissions else "None"
        firebase_note = (
            "\n## Firebase Setup\n\n"
            "1. In Firebase Console, add an Android app with package name `"
            + self.package_id
            + "`.\n"
            "2. Download `google-services.json` and place it at `app/google-services.json` (already listed in `.gitignore`).\n"
            "3. Never hardcode private credentials or service account keys in Kotlin source files.\n"
            if self.include_firebase
            else ""
        )
        return f"""# {safe_name} (Android Studio Project)

Exported from **{self.source_filename}** using the Dolphin Language (DPL) Android Backend (`android-kotlin` v{ANDROID_BACKEND_VERSION}).

- **Package ID**: `{self.package_id}`
- **DPL Version**: {program.version or '1.0'}
- **Target**: Kotlin 2.0 + Jetpack Compose (Material 3) + Navigation Compose
- **SDK**: `minSdk {self.min_sdk}`, `targetSdk {self.target_sdk}`
- **Version**: `{self.version_name}` (`versionCode {self.version_code}`)
- **IR Instructions**: {len(program.instructions)}
- **Declared Permissions**: {perms}
- **Firebase Template**: {'Enabled' if self.include_firebase else 'Disabled'}

> **Note:** This export contains the Android Studio source and Gradle build files only. No APK or AAB binary has been prebuilt.

## Build Instructions (Android Studio)

1. Extract this archive into a local folder.
2. Open **Android Studio** (Ladybug 2024.2 or newer) with JDK 17.
3. Click **File → Open** and select the extracted project folder.
4. Wait for Gradle Sync to download Android Gradle Plugin and Compose dependencies.
5. Select an emulator or connected Android device and click **Run** (or run `gradle assembleDebug` if Gradle is installed).

## Security Defaults

- `android:allowBackup="false"` and `android:usesCleartextTraffic="false"` in `AndroidManifest.xml`.
- Hardware capabilities (Camera, GPS, Bluetooth) are emitted only when explicitly requested and check Android runtime permissions before use.
- DPL runtime enforces hard caps on execution steps, loop iterations, recursion depth, string length, collections, and output size.
{firebase_note}"""


def compile_to_android_project(
    code: str,
    *,
    source_filename: str = "main.dpl",
    package_id: Optional[str] = None,
    permissions: Optional[Sequence[str]] = None,
    include_firebase: bool = False,
    min_sdk: int = 24,
    target_sdk: int = 35,
    version_name: str = "1.0.0",
    version_code: int = 1,
    default_inputs: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Run Lexer -> Parser -> Semantic -> IR -> IRVerifier -> KotlinComposeAndroidBackend."""
    result: Dict[str, Any] = {
        "ok": False,
        "target": "android-kotlin",
        "compilerVersion": ANDROID_BACKEND_VERSION,
        "apkGenerated": False,
        "appName": None,
        "packageId": None,
        "version": None,
        "sourceFile": _safe_filename(source_filename),
        "permissions": [],
        "includeFirebase": bool(include_firebase),
        "irCount": 0,
        "files": [],
        "totalBytes": 0,
        "warnings": [],
        "errors": [],
        "allowedPermissions": list(ALLOWED_ANDROID_PERMISSIONS),
        "supportedModules": sorted(SUPPORTED_STDLIB_MODULES),
    }

    try:
        tokens = Lexer(code).tokenize()
        program = Parser(tokens).parse()
        result["appName"] = program.app_name
        result["version"] = program.version

        sem = SemanticAnalyzer().analyze(program)
        result["warnings"] = sem["warnings"]
        if not sem["valid"]:
            result["errors"] = sem["errors"]
            return result

        ir_instructions = IRGenerator().generate(program)
        result["irCount"] = len(ir_instructions)
        verified = IRVerifier().verify(ir_instructions)

        resolved_pkg = package_id.strip() if isinstance(package_id, str) and package_id.strip() else default_package_id_for_app(program.app_name)
        backend = KotlinComposeAndroidBackend(
            package_id=resolved_pkg,
            permissions=permissions,
            include_firebase=include_firebase,
            min_sdk=min_sdk,
            target_sdk=target_sdk,
            version_name=version_name,
            version_code=version_code,
            source_filename=source_filename,
            imported_modules=[imp.path for imp in program.imports],
            default_inputs=default_inputs,
        )
        artifacts = backend.emit_verified(program.app_name, verified)
        files = [
            {
                "path": art.path,
                "content": art.content,
                "bytes": len(art.content.encode("utf-8")),
            }
            for art in artifacts
        ]
        result["ok"] = True
        result["packageId"] = backend.package_id
        result["permissions"] = list(backend.permissions)
        result["files"] = files
        result["totalBytes"] = sum(f["bytes"] for f in files)
    except (DPLError, IRVerificationError) as err:
        result["errors"].append(err.to_diagnostic().to_dict())
    except Exception:  # pragma: no cover - defensive guard
        result["errors"].append(
            {
                "stage": "compiler",
                "severity": "error",
                "message": "Internal compiler error while generating Android project.",
                "line": 1,
                "column": 1,
            }
        )

    return result
