# Dolphin Language (DPL) — Android Application Engine (`android-kotlin`)

Phase 6 implements `dpl.extensions.AndroidBackend` via `KotlinComposeAndroidBackend` (`dpl/android_backend.py`), translating verified DPL Three-Address IR into an exportable **Android Studio project** targeting **Kotlin 2.0**, **Jetpack Compose (Material 3)**, **Navigation Compose**, and **Gradle Kotlin DSL**.

> **Build Scope Note:** The engine exports complete Android Studio source and Gradle build files. It does **not** claim APK/AAB generation unless an actual Android SDK / Gradle build runs and succeeds.

---

## 1. DPL Android UI Syntax Proposal (Design Draft — Not Yet Parsed in Core v0.1/v0.2)

The following declarative syntax is proposed for future DPL mobile UI milestones so developers can author native multi-screen Compose apps directly in `.dpl` source files while lowering logic through the existing verified IR:

```dpl
DOLPHIN 1.0

APP "FieldNotes"
PACKAGE "com.example.fieldnotes"

PERMISSION CAMERA
PERMISSION LOCATION

SCREEN Home {
  STATE note = ""
  COLUMN(padding = 16, spacing = 12) {
    TEXT("Field Notes", style = "headline")
    INPUT_FIELD(value = note, label = "Observation")
    ROW(spacing = 8) {
      BUTTON("Save") {
        PRINT "Saved:", note
      }
      BUTTON("Open Camera") {
        NAVIGATE("Capture")
      }
    }
  }
}

SCREEN Capture {
  COLUMN(padding = 16) {
    TEXT("Camera Preview", style = "title")
    CAMERA_VIEW(onCapture = handlePhoto)
    BUTTON("Back") {
      NAVIGATE_BACK()
    }
  }
}

START {
  LAUNCH_SCREEN(Home)
}
```

### Proposed Grammar Mapping to Jetpack Compose

| DPL Construct (Proposed) | Generated Compose Target |
| :--- | :--- |
| `PACKAGE "com.x.y"` | `applicationId` / Kotlin `package` |
| `PERMISSION CAMERA \| LOCATION \| BLUETOOTH \| INTERNET` | Manifest `<uses-permission>` + runtime permission launcher |
| `SCREEN Name { ... }` | `@Composable fun NameScreen(...)` + `NavHost` route |
| `STATE x = expr` | `var x by remember { mutableStateOf(...) }` |
| `COLUMN { ... }` / `ROW { ... }` | `Column` / `Row` |
| `TEXT(...)` / `BUTTON(...)` / `INPUT_FIELD(...)` | `Text` / `Button` / `OutlinedTextField` |
| `NAVIGATE("Route")` / `NAVIGATE_BACK()` | `navController.navigate(...)` / `popBackStack()` |

*Current Phase 6 implementation* compiles any supported DPL IR program (v0.1/v0.2 syntax + `STRING`, `NUMBER`, `BOOLEAN`, `MATH`) into a working 3-tab Jetpack Compose application (`Console`, `Variables`, `Permissions`) with reusable Material 3 components, Compose Navigation, and permission-gated hardware capability modules.

---

## 2. Generated Android Studio Project Structure

```text
<app>-android/
├── .gitignore                              # Excludes app/google-services.json & build/
├── settings.gradle.kts
├── build.gradle.kts                        # AGP 8.7.2, Kotlin 2.0.21, Compose 2.0.21
├── gradle.properties
├── gradle/wrapper/gradle-wrapper.properties
├── README.md
└── app/
    ├── build.gradle.kts                    # Material 3, Compose BOM, Navigation Compose
    ├── proguard-rules.pro
    ├── google-services.json.template       # Only when Firebase template is enabled
    └── src/main/
        ├── AndroidManifest.xml             # Hardened defaults + explicit permissions
        ├── res/values/
        │   ├── strings.xml
        │   └── themes.xml
        └── java/<package/path>/
            ├── MainActivity.kt
            ├── runtime/DplRuntime.kt       # Sandboxed Kotlin IR runtime + error types
            ├── program/DplProgram.kt       # Lowered verified DPL IR
            ├── ui/
            │   ├── theme/Theme.kt
            │   ├── components/DplComponents.kt
            │   ├── navigation/DplNavGraph.kt
            │   └── screens/
            │       ├── HomeScreen.kt
            │       ├── VariablesScreen.kt
            │       └── CapabilitiesScreen.kt
            ├── capabilities/               # Generated only when explicitly enabled
            │   ├── CameraCapability.kt
            │   ├── LocationCapability.kt
            │   └── BluetoothCapability.kt
            └── firebase/                   # Generated only when Firebase is enabled
                └── FirebaseConfig.kt
```

---

## 3. Explicit Permissions & Hardware Capabilities

All permissions are **opt-in and denied by default**. Only the following validated keys are accepted:

- `internet` → `android.permission.INTERNET` (HTTPS enforced via `usesCleartextTraffic="false"`).
- `camera` → `android.permission.CAMERA` + optional hardware feature + `CameraCapability.kt` + runtime request launcher.
- `location` → `ACCESS_FINE_LOCATION` + `ACCESS_COARSE_LOCATION` + `LocationCapability.kt` + runtime request launcher.
- `bluetooth` → `BLUETOOTH_SCAN` (`neverForLocation`) + `BLUETOOTH_CONNECT` (API 31+), legacy `BLUETOOTH`/`BLUETOOTH_ADMIN` capped at `maxSdkVersion="30"`, + `BluetoothCapability.kt` + runtime request launcher.

---

## 4. Secure Firebase Configuration

When **Firebase template** is enabled:

1. No real API keys are ever generated or committed.
2. `app/google-services.json.template` contains placeholder fields pre-bound to your `packageId`.
3. `app/google-services.json` is added to `.gitignore`.
4. `app/build.gradle.kts` conditionally applies `com.google.gms.google-services` only once `app/google-services.json` exists locally, so the project syncs cleanly before credentials are added.
5. `FirebaseConfig.kt` checks `google_app_id` resource presence at runtime without throwing or logging secrets.

---

## 5. Android Studio Build Instructions

1. In Dolphin IDE, open your `.dpl` file and click **Android** in the editor toolbar.
2. Configure your **Package ID** (e.g. `com.example.myapp`), **minSdk**, **Version**, explicit **Permissions**, and optional **Firebase template**.
3. Click **Download .zip** and extract the archive locally.
4. Open **Android Studio** (Ladybug 2024.2+ with JDK 17).
5. Select **File → Open** and choose the extracted folder.
6. Allow Gradle Sync to complete.
7. Run on an Android emulator or device, or build from the terminal with Gradle installed:
   ```bash
   gradle assembleDebug
   # For release App Bundle (after configuring a signing key):
   gradle bundleRelease
   ```
