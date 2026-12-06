import type { ExampleProgram } from "../types/dpl";

export const EXAMPLE_PROGRAMS: ExampleProgram[] = [
  {
    id: "first-program",
    name: "FirstProgram.dpl",
    summary: "Canonical DPL v0.1 hello world with variables and PRINT",
    code: `DOLPHIN 1.0

APP "FirstProgram"

START {
  LET name = "Dolphin"
  LET version = 1
  PRINT name
  PRINT version
}`,
  },
  {
    id: "arithmetic-logic",
    name: "ArithmeticAndLogic.dpl",
    summary: "Numbers, operator precedence, booleans, and built-in functions",
    code: `DOLPHIN 1.0

APP "ArithmeticAndLogic"

START {
  LET price = 24.5
  LET quantity = 3
  LET subtotal = price * quantity
  LET tax = ROUND(subtotal * 0.08, 2)
  LET total = subtotal + tax
  LET qualified = total >= 50 AND NOT FALSE

  PRINT "Subtotal:", subtotal
  PRINT "Tax (8%):", tax
  PRINT "Total:", total
  PRINT "Free shipping:", qualified
  PRINT "Type of total:", TYPE(total)
}`,
  },
  {
    id: "conditionals-loops",
    name: "FizzBuzzLoop.dpl",
    summary: "REPEAT range loop combined with IF / ELSE IF / ELSE branches",
    code: `DOLPHIN 1.0

APP "FizzBuzzLoop"

START {
  REPEAT n FROM 1 TO 15 {
    IF n % 15 == 0 {
      PRINT "FizzBuzz"
    } ELSE IF n % 3 == 0 {
      PRINT "Fizz"
    } ELSE IF n % 5 == 0 {
      PRINT "Buzz"
    } ELSE {
      PRINT n
    }
  }
}`,
  },
  {
    id: "functions-recursion",
    name: "Fibonacci.dpl",
    summary: "User-defined functions, recursion, and RETURN values",
    code: `DOLPHIN 1.0

APP "Fibonacci"

FUNC fib(n) {
  IF n <= 1 {
    RETURN n
  }
  RETURN fib(n - 1) + fib(n - 2)
}

FUNC banner(title) {
  PRINT "=== " + title + " ==="
}

START {
  banner("First 10 Fibonacci Numbers")
  REPEAT i FROM 0 TO 9 {
    PRINT "fib(" + TO_STR(i) + ") =", fib(i)
  }
}`,
  },
  {
    id: "interactive-input",
    name: "InteractiveGreeting.dpl",
    summary: "Reading lines from Program Input using INPUT and TO_NUM",
    defaultInputs: "Elena\n28",
    code: `DOLPHIN 1.0

APP "InteractiveGreeting"

START {
  INPUT name "What is your name?"
  LET ageText = INPUT("How old are you?")
  LET age = TO_NUM(ageText)

  PRINT "Welcome, " + name + "!"
  IF age >= 18 {
    PRINT "Status: Adult account (" + TO_STR(LEN(name)) + " char username)"
  } ELSE {
    PRINT "Status: Student account"
  }
}`,
  },
  {
    id: "ai-assistant",
    name: "AIAssistant.dpl",
    summary: "Using the modular IMPORT AI standard library via server capability bridge",
    code: `DOLPHIN 1.0

APP "AIAssistant"

IMPORT AI

START {
  LET question = "Explain artificial intelligence in two sentences."
  LET answer = AI.GENERATE(question)
  PRINT "Answer:", answer

  LET translated = AI.TRANSLATE(answer, "Spanish")
  PRINT "Spanish:", translated
}`,
  },
  {
    id: "error-demo",
    name: "DiagnosticDemo.dpl",
    summary: "Intentional semantic error to inspect line-numbered diagnostics",
    code: `DOLPHIN 1.0

APP "DiagnosticDemo"

FUNC add(a, b) {
  RETURN a + b
}

START {
  LET x = 10
  PRINT add(x)
  PRINT unknownVariable
}`,
  },
];

export const BUILTIN_DOCS = [
  { name: "LEN(str)", args: "1", returns: "NUMBER", description: "Returns the character length of a string." },
  { name: "TO_NUM(val)", args: "1", returns: "NUMBER", description: "Parses a numeric string or converts a boolean to 1 / 0." },
  { name: "TO_STR(val)", args: "1", returns: "STRING", description: "Formats any DPL runtime value as a string." },
  { name: "TYPE(val)", args: "1", returns: "STRING", description: "Returns NUMBER, STRING, BOOLEAN, or NULL." },
  { name: "ABS(num)", args: "1", returns: "NUMBER", description: "Returns the absolute value of a number." },
  { name: "ROUND(num, [digits])", args: "1–2", returns: "NUMBER", description: "Rounds a number to an integer or given decimal places." },
];

export const FUTURE_INTERFACES = [
  {
    name: "AndroidBackend",
    file: "dpl/android_backend.py",
    status: "Implemented (Kotlin / Compose)",
    description: "Lowers verified DPL IR into exportable Android Studio projects with Kotlin 2.0, Jetpack Compose (Material 3), Navigation, Gradle Kotlin DSL, permission-gated capabilities, and Firebase template config.",
    methods: "emit(app_name, instructions), emit_verified(app_name, program), configure_manifest(package_id, permissions)",
  },
  {
    name: "WebBackend",
    file: "dpl/web_backend.py",
    status: "Implemented (ES2022)",
    description: "Compiles verified DPL IR into standalone ES2022 JavaScript web projects with runtime layer, strict CSP, and Source Map v3.",
    methods: "emit(app_name, instructions), emit_verified(app_name, program), emit_bundle_entry(app_name, mount_selector)",
  },
  {
    name: "AILibraryInterface",
    file: "dpl/ai_stdlib.py",
    status: "Implemented (Server Adapter)",
    description: "Optional server-side AI standard library (IMPORT AI) with GENERATE, ANALYZE, SUMMARIZE, TRANSLATE, CLASSIFY, CODE, EXPLAIN, and document analysis hooks.",
    methods: "generate_text(model, prompt), analyze_document(mime_type, data, question)",
  },
  {
    name: "DatabaseLibraryInterface",
    file: "dpl/db_stdlib.py",
    status: "Implemented (SQLite + Adapters)",
    description: "Permission-gated parameterized SQL engine (IMPORT DB) with SQLite adapter, transactions, schema inspection, timeouts, and optional PostgreSQL/MySQL adapters.",
    methods: "query(sql, params), execute(sql, params), begin(), commit(), rollback(), tables(), table_info(table)",
  },
  {
    name: "HardwareLibraryInterface",
    file: "dpl/extensions.py",
    status: "Not Implemented (Deferred — Phase 8)",
    description: "Abstract embedded GPIO, digital I/O, and bounded UART/serial communication contract. Concrete drivers are not included in v1.0.0.",
    methods: "pin_mode(pin, mode), digital_write(pin, high), read_serial(port, max_bytes)",
  },
  {
    name: "SelfHostingCompilerSpec",
    file: "dpl/bootstrap.py",
    status: "Implemented (Stage 3)",
    description: "Complete 6-module DPL-in-DPL front-end compiler (dpl/selfhost/) matching Python reference IR byte-for-byte with deterministic fixpoint verification.",
    methods: "bootstrap_stage(), verify_fixpoint(stage_a_ir, stage_b_ir)",
  },
];
