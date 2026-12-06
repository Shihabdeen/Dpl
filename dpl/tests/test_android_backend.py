"""Unit and validation tests for DPL Phase 6 Android Application Engine."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from dpl.android_backend import (
    ANDROID_BACKEND_VERSION,
    AndroidCompileError,
    KotlinComposeAndroidBackend,
    compile_to_android_project,
    validate_package_id,
    validate_permissions,
)
from dpl.extensions import AndroidBackend
from dpl.ir import IRGenerator
from dpl.lexer import Lexer
from dpl.parser import Parser
from dpl.semantic import SemanticAnalyzer

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CLI_PATH = os.path.join(REPO_ROOT, "dpl", "cli.py")
ANDROID_NS = "{http://schemas.android.com/apk/res/android}"


def _android_sdk_available() -> bool:
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    return bool(sdk and os.path.isdir(sdk) and shutil.which("gradle"))


class TestDPLAndroidBackend(unittest.TestCase):
    def test_01_implements_android_backend_contract(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "HelloAndroid"\nSTART {\n  PRINT "Hello Android"\n}'
        program = Parser(Lexer(code).tokenize()).parse()
        self.assertTrue(SemanticAnalyzer().analyze(program)["valid"])
        ir = IRGenerator().generate(program)

        backend = KotlinComposeAndroidBackend(package_id="com.example.helloandroid")
        self.assertIsInstance(backend, AndroidBackend)
        self.assertEqual(backend.target_name, "android-kotlin")
        self.assertEqual(backend.status, "implemented")

        artifacts = backend.emit("HelloAndroid", ir)
        paths = {a.path for a in artifacts}
        required = {
            ".gitignore",
            "settings.gradle.kts",
            "build.gradle.kts",
            "gradle.properties",
            "gradle/wrapper/gradle-wrapper.properties",
            "app/proguard-rules.pro",
            "app/build.gradle.kts",
            "app/src/main/AndroidManifest.xml",
            "app/src/main/res/values/strings.xml",
            "app/src/main/res/values/themes.xml",
            "app/src/main/java/com/example/helloandroid/MainActivity.kt",
            "app/src/main/java/com/example/helloandroid/runtime/DplRuntime.kt",
            "app/src/main/java/com/example/helloandroid/program/DplProgram.kt",
            "app/src/main/java/com/example/helloandroid/ui/theme/Theme.kt",
            "app/src/main/java/com/example/helloandroid/ui/components/DplComponents.kt",
            "app/src/main/java/com/example/helloandroid/ui/navigation/DplNavGraph.kt",
            "app/src/main/java/com/example/helloandroid/ui/screens/HomeScreen.kt",
            "app/src/main/java/com/example/helloandroid/ui/screens/VariablesScreen.kt",
            "app/src/main/java/com/example/helloandroid/ui/screens/CapabilitiesScreen.kt",
            "README.md",
        }
        self.assertEqual(paths, required)

    def test_02_package_id_validation(self) -> None:
        valid_ids = [
            "com.example.app",
            "org.dolphin_lang.field_notes",
            "io.github.user1.demo2",
        ]
        for pid in valid_ids:
            self.assertEqual(validate_package_id(pid), pid)

        invalid_ids = [
            "",
            "singleword",
            "Com.Example.Upper",
            "com.example.my-app",
            "123.example.app",
            "com..empty",
            "com.example.",
            "com.class.app",      # Java reserved keyword
            "com.example.fun",    # Kotlin reserved keyword
            "com.object.test",    # Kotlin reserved keyword
            "com.return.demo",    # Java/Kotlin reserved keyword
            "com.example." + ("a" * 130),
        ]
        for bad in invalid_ids:
            with self.subTest(bad=bad):
                with self.assertRaises(AndroidCompileError):
                    validate_package_id(bad)

    def test_03_permission_validation(self) -> None:
        self.assertEqual(validate_permissions([]), [])
        self.assertEqual(
            validate_permissions(["camera", "location", "camera", "bluetooth", "internet"]),
            ["camera", "location", "bluetooth", "internet"],
        )
        for bad in [
            ["READ_CONTACTS"],
            ["android.permission.CAMERA"],
            ['camera" /><evil />'],
            ["shell"],
        ]:
            with self.subTest(bad=bad):
                with self.assertRaises(AndroidCompileError):
                    validate_permissions(bad)

    def test_04_manifest_xml_validation_and_hardening(self) -> None:
        backend = KotlinComposeAndroidBackend(package_id="com.dolphin.secureapp")
        xml_text = backend.configure_manifest(
            "com.dolphin.secureapp", ["internet", "camera", "location", "bluetooth"]
        )
        root = ET.fromstring(xml_text)
        self.assertEqual(root.tag, "manifest")

        perms = [el.attrib.get(f"{ANDROID_NS}name") for el in root.findall("uses-permission")]
        self.assertIn("android.permission.INTERNET", perms)
        self.assertIn("android.permission.CAMERA", perms)
        self.assertIn("android.permission.ACCESS_FINE_LOCATION", perms)
        self.assertIn("android.permission.ACCESS_COARSE_LOCATION", perms)
        self.assertIn("android.permission.BLUETOOTH_SCAN", perms)
        self.assertIn("android.permission.BLUETOOTH_CONNECT", perms)
        self.assertIn("android.permission.BLUETOOTH", perms)
        self.assertIn("android.permission.BLUETOOTH_ADMIN", perms)

        # Legacy Bluetooth permissions must be capped at maxSdkVersion="30"
        for el in root.findall("uses-permission"):
            if el.attrib.get(f"{ANDROID_NS}name") in (
                "android.permission.BLUETOOTH",
                "android.permission.BLUETOOTH_ADMIN",
            ):
                self.assertEqual(el.attrib.get(f"{ANDROID_NS}maxSdkVersion"), "30")

        app_el = root.find("application")
        self.assertIsNotNone(app_el)
        assert app_el is not None
        self.assertEqual(app_el.attrib.get(f"{ANDROID_NS}allowBackup"), "false")
        self.assertEqual(app_el.attrib.get(f"{ANDROID_NS}usesCleartextTraffic"), "false")

        activities = app_el.findall("activity")
        self.assertEqual(len(activities), 1)
        self.assertEqual(activities[0].attrib.get(f"{ANDROID_NS}exported"), "true")

        # Default (zero permissions) emits zero uses-permission tags
        minimal_xml = backend.configure_manifest("com.dolphin.secureapp", [])
        minimal_root = ET.fromstring(minimal_xml)
        self.assertEqual(len(minimal_root.findall("uses-permission")), 0)

    def test_05_conditional_capability_modules(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "CapTest"\nSTART {\n  PRINT "ok"\n}'

        no_perms = compile_to_android_project(code, package_id="com.dolphin.captest", permissions=[])
        self.assertTrue(no_perms["ok"])
        self.assertFalse(no_perms["apkGenerated"])
        paths_none = {f["path"] for f in no_perms["files"]}
        self.assertFalse(any("/capabilities/" in p for p in paths_none))

        all_perms = compile_to_android_project(
            code,
            package_id="com.dolphin.captest",
            permissions=["camera", "location", "bluetooth"],
        )
        self.assertTrue(all_perms["ok"])
        fmap = {f["path"]: f["content"] for f in all_perms["files"]}
        self.assertIn("app/src/main/java/com/dolphin/captest/capabilities/CameraCapability.kt", fmap)
        self.assertIn("app/src/main/java/com/dolphin/captest/capabilities/LocationCapability.kt", fmap)
        self.assertIn("app/src/main/java/com/dolphin/captest/capabilities/BluetoothCapability.kt", fmap)

        cap_screen = fmap["app/src/main/java/com/dolphin/captest/ui/screens/CapabilitiesScreen.kt"]
        self.assertIn("RequestPermission()", cap_screen)
        self.assertIn("RequestMultiplePermissions()", cap_screen)

    def test_06_firebase_secure_configuration(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "FbApp"\nSTART {\n  PRINT "hi"\n}'
        res = compile_to_android_project(
            code, package_id="com.dolphin.fbapp", permissions=[], include_firebase=True
        )
        self.assertTrue(res["ok"])
        self.assertIn("internet", res["permissions"])

        fmap = {f["path"]: f["content"] for f in res["files"]}
        self.assertIn("app/google-services.json.template", fmap)
        self.assertIn("app/src/main/java/com/dolphin/fbapp/firebase/FirebaseConfig.kt", fmap)
        self.assertNotIn("app/google-services.json", fmap)
        self.assertIn("app/google-services.json", fmap[".gitignore"])

        tpl = json.loads(fmap["app/google-services.json.template"])
        self.assertEqual(
            tpl["client"][0]["client_info"]["android_client_info"]["package_name"],
            "com.dolphin.fbapp",
        )
        api_key_val = tpl["client"][0]["api_key"][0]["current_key"]
        self.assertFalse(api_key_val.startswith("AIza"))
        self.assertIn("REPLACE_WITH_KEY", api_key_val)

        app_gradle = fmap["app/build.gradle.kts"]
        self.assertIn('if (file("google-services.json").exists())', app_gradle)
        self.assertIn("firebase-bom", app_gradle)

    def test_07_gradle_project_validation(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "GradleCheck"\nSTART {\n  PRINT 1 + 2\n}'
        res = compile_to_android_project(
            code,
            package_id="com.dolphin.gradlecheck",
            min_sdk=26,
            target_sdk=35,
            version_name="2.1.0",
            version_code=7,
        )
        self.assertTrue(res["ok"])
        fmap = {f["path"]: f["content"] for f in res["files"]}

        self.assertIn('include(":app")', fmap["settings.gradle.kts"])
        self.assertIn('rootProject.name = "GradleCheck"', fmap["settings.gradle.kts"])
        self.assertIn('id("com.android.application")', fmap["build.gradle.kts"])
        self.assertIn('id("org.jetbrains.kotlin.plugin.compose")', fmap["build.gradle.kts"])
        self.assertIn("android.useAndroidX=true", fmap["gradle.properties"])
        self.assertIn("gradle-8.9-bin.zip", fmap["gradle/wrapper/gradle-wrapper.properties"])

        app_gradle = fmap["app/build.gradle.kts"]
        self.assertIn('namespace = "com.dolphin.gradlecheck"', app_gradle)
        self.assertIn('applicationId = "com.dolphin.gradlecheck"', app_gradle)
        self.assertIn("minSdk = 26", app_gradle)
        self.assertIn("targetSdk = 35", app_gradle)
        self.assertIn("versionCode = 7", app_gradle)
        self.assertIn('versionName = "2.1.0"', app_gradle)
        self.assertIn("compose = true", app_gradle)
        self.assertIn("navigation-compose", app_gradle)

        # Invalid SDK / version options rejected
        bad_sdk = compile_to_android_project(code, min_sdk=19)
        self.assertFalse(bad_sdk["ok"])
        bad_ver = compile_to_android_project(code, version_name='1.0"; exec("x")')
        self.assertFalse(bad_ver["ok"])

    def test_08_kotlin_generation_and_template_injection_escaping(self) -> None:
        code = """DOLPHIN 1.0
APP "Quote's & <Tag> ${evil}"
IMPORT MATH
IMPORT STRING

FUNC fib(n) {
  IF n <= 1 {
    RETURN n
  }
  RETURN fib(n - 1) + fib(n - 2)
}

START {
  LET secret = "${Runtime.getRuntime().exec(\\"id\\")}"
  LET items = [1, 2, 3]
  LET m = {"k": "v"}
  INPUT user "Name?"
  PRINT STRING.UPPER(user), MATH.SQRT(16), fib(6), secret, items[0], m["k"]
}"""
        res = compile_to_android_project(code, package_id="com.dolphin.escapetest")
        self.assertTrue(res["ok"], f"Compile failed: {res['errors']}")
        fmap = {f["path"]: f["content"] for f in res["files"]}

        prog_kt = fmap["app/src/main/java/com/dolphin/escapetest/program/DplProgram.kt"]
        self.assertIn("package com.dolphin.escapetest.program", prog_kt)
        self.assertIn("private fun dplFn0(", prog_kt)
        self.assertIn("private fun dplStart(", prog_kt)
        # Every `$` inside string literals must be escaped so Kotlin does NOT interpolate `${...}`
        self.assertIn("\\${evil}", prog_kt)
        self.assertIn("\\${Runtime.getRuntime().exec(", prog_kt)
        self.assertNotIn('"${Runtime', prog_kt)

        # strings.xml must remain valid XML
        strings_root = ET.fromstring(fmap["app/src/main/res/values/strings.xml"])
        self.assertEqual(strings_root.tag, "resources")

    def test_09_unsupported_server_modules_rejected(self) -> None:
        for mod, call in [("AI", 'AI.GENERATE("hi")'), ("FILE", 'FILE.EXISTS("x")'), ("HTTP", 'HTTP.GET("https://x.com")')]:
            with self.subTest(mod=mod):
                code = f'DOLPHIN 1.0\nAPP "Bad"\nIMPORT {mod}\nSTART {{\n  PRINT {call}\n}}'
                res = compile_to_android_project(code)
                self.assertFalse(res["ok"])
                self.assertEqual(res["files"], [])
                self.assertTrue(any(mod in e["message"] for e in res["errors"]))

    def test_10_isolated_cli_compile_android_under_sandbox(self) -> None:
        payload = json.dumps(
            {
                "code": 'DOLPHIN 1.0\nAPP "CliAndroid"\nSTART {\n  PRINT "ok"\n}',
                "sourceFileName": "CliAndroid.dpl",
                "packageId": "com.dolphin.cliandroid",
                "permissions": ["camera"],
                "includeFirebase": True,
            }
        )
        proc = subprocess.run(
            [sys.executable, "-I", "-B", CLI_PATH, "--compile-android"],
            input=payload,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["target"], "android-kotlin")
        self.assertEqual(data["compilerVersion"], ANDROID_BACKEND_VERSION)
        self.assertFalse(data["apkGenerated"])
        self.assertEqual(data["packageId"], "com.dolphin.cliandroid")
        self.assertIn("camera", data["permissions"])
        self.assertIn("internet", data["permissions"])

    @unittest.skipUnless(_android_sdk_available(), "Android SDK + Gradle not installed in this environment")
    def test_11_gradle_assemble_debug_when_sdk_available(self) -> None:
        code = 'DOLPHIN 1.0\nAPP "SdkBuild"\nSTART {\n  PRINT "built"\n}'
        res = compile_to_android_project(code, package_id="com.dolphin.sdkbuild")
        self.assertTrue(res["ok"])
        with tempfile.TemporaryDirectory(prefix="dpl_android_sdk_") as tmpdir:
            for f in res["files"]:
                target = os.path.join(tmpdir, f["path"])
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "w", encoding="utf-8") as fh:
                    fh.write(f["content"])
            proc = subprocess.run(
                ["gradle", "assembleDebug", "--no-daemon"],
                cwd=tmpdir,
                capture_output=True,
                text=True,
                timeout=300,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
