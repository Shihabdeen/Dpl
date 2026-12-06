import "dotenv/config";
import { spawn } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { GoogleGenAI, Type } from "@google/genai";
import express from "express";
import multer from "multer";
import { createServer as createViteServer } from "vite";
import {
  ConcurrencyLimiter,
  GeminiQuotaGuard,
  SlidingWindowRateLimiter,
  createReadOnlySandboxDir,
  hashClientIp,
  logSecurityEvent,
  mapUpstreamGeminiError,
  probeUnshareNetworkIsolation,
  validateDocumentUpload,
} from "./server/security.ts";
import { AICapabilityService, GeminiAIProvider } from "./server/ai.ts";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PORT = Number(process.env.PORT) || 3000;
const MAX_CODE_BYTES = 65_536;
const MAX_JSON_BODY = "128kb";
const MAX_STDOUT_BYTES = 8_388_608;
const EXEC_TIMEOUT_MS = 3_500;
const TEST_TIMEOUT_MS = 90_000;
const BOOTSTRAP_TIMEOUT_MS = 90_000;
const MAX_UPLOAD_BYTES = 15 * 1024 * 1024; // 15 MB inlineData limit

const MAX_CONCURRENT_EXEC = Number(process.env.DPL_MAX_CONCURRENT_EXEC) || 4;
const MAX_EXEC_PER_MIN = Number(process.env.DPL_MAX_EXEC_PER_MIN) || 60;
const MAX_DOCS_PER_MIN = Number(process.env.DPL_MAX_DOCS_PER_MIN) || 10;
const MAX_GEMINI_DAILY_REQ = Number(process.env.GEMINI_DAILY_MAX_REQUESTS) || 200;
const MAX_GEMINI_DAILY_BYTES = Number(process.env.GEMINI_DAILY_MAX_BYTES) || 200 * 1024 * 1024;

const DPL_CLI_PATH = path.resolve(__dirname, "dpl", "cli.py");
const DPL_TEST_RUNNER_PATH = path.resolve(__dirname, "dpl", "tests", "run_json.py");
const DPL_BOOTSTRAP_PATH = path.resolve(__dirname, "dpl", "bootstrap.py");

// Dedicated empty read-only working directory for untrusted DPL executions
const SANDBOX_CWD = createReadOnlySandboxDir();
const NETWORK_NAMESPACE_AVAILABLE = probeUnshareNetworkIsolation();

const MAX_AI_PER_MIN = Number(process.env.DPL_MAX_AI_PER_MIN) || 20;
const AI_EXEC_TIMEOUT_MS = 45_000;
const CAPABILITY_REQ_PREFIX = "__DPL_CAP_REQ__";

const execConcurrency = new ConcurrencyLimiter(MAX_CONCURRENT_EXEC);
const heavyConcurrency = new ConcurrencyLimiter(1);
const execRateLimiter = new SlidingWindowRateLimiter(MAX_EXEC_PER_MIN, 60_000);
const docsRateLimiter = new SlidingWindowRateLimiter(MAX_DOCS_PER_MIN, 60_000);
const aiRateLimiter = new SlidingWindowRateLimiter(MAX_AI_PER_MIN, 60_000);
const heavyRateLimiter = new SlidingWindowRateLimiter(15, 60_000);
const geminiQuota = new GeminiQuotaGuard(MAX_GEMINI_DAILY_REQ, MAX_GEMINI_DAILY_BYTES);
const aiCapabilityService = new AICapabilityService({
  provider: new GeminiAIProvider(),
  quota: geminiQuota,
  rateLimiter: aiRateLimiter,
});

function createGeminiClient(): GoogleGenAI | null {
  const apiKey = process.env.GEMINI_API_KEY;
  if (!apiKey || apiKey === "MY_GEMINI_API_KEY") {
    return null;
  }
  return new GoogleGenAI({
    apiKey,
    httpOptions: {
      headers: {
        "User-Agent": "aistudio-build",
      },
    },
  });
}

interface PythonRunOptions {
  scriptPath: string;
  stdinPayload: string;
  timeoutMs: number;
  maxStdoutBytes: number;
  useReadOnlyCwd: boolean;
  isolateNetwork: boolean;
  extraArgs?: string[];
}

function runIsolatedPython(
  opts: PythonRunOptions
): Promise<{ stdout: string; stderr: string; exitCode: number | null; timedOut: boolean }> {
  return new Promise((resolve, reject) => {
    // Strictly disable shell execution (shell: false).
    // Wrap inside `unshare -rn` (user + network namespace with no external interfaces) when supported.
    const useUnshare = opts.isolateNetwork && NETWORK_NAMESPACE_AVAILABLE;
    const extra = opts.extraArgs ?? [];
    const command = useUnshare ? "unshare" : "python3";
    const args = useUnshare
      ? ["-rn", "python3", "-I", "-B", opts.scriptPath, ...extra]
      : ["-I", "-B", opts.scriptPath, ...extra];

    const child = spawn(command, args, {
      shell: false,
      cwd: opts.useReadOnlyCwd ? SANDBOX_CWD : __dirname,
      // Explicitly stripped environment: zero host secrets or API keys are passed.
      env: {
        PATH: "/usr/local/bin:/usr/bin:/bin",
        PYTHONHASHSEED: "0",
        PYTHONIOENCODING: "utf-8",
        LANG: "C.UTF-8",
        PYTHONDONTWRITEBYTECODE: "1",
      },
      stdio: ["pipe", "pipe", "pipe"],
    });

    let stdout = "";
    let stderr = "";
    let timedOut = false;
    let outputExceeded = false;

    const timer = setTimeout(() => {
      timedOut = true;
      child.kill("SIGKILL");
    }, opts.timeoutMs);

    child.stdout.setEncoding("utf-8");
    child.stdout.on("data", (chunk: string) => {
      if (stdout.length + chunk.length > opts.maxStdoutBytes) {
        outputExceeded = true;
        child.kill("SIGKILL");
        return;
      }
      stdout += chunk;
    });

    child.stderr.setEncoding("utf-8");
    child.stderr.on("data", (chunk: string) => {
      if (stderr.length < 16_384) {
        stderr += chunk;
      }
    });

    child.on("error", (err) => {
      clearTimeout(timer);
      reject(err);
    });

    child.on("close", (code) => {
      clearTimeout(timer);
      if (outputExceeded) {
        reject(new Error("Execution output exceeded sandbox buffer limit."));
        return;
      }
      resolve({ stdout, stderr, exitCode: code, timedOut });
    });

    child.stdin.on("error", () => {
      // Child exited before consuming stdin
    });
    child.stdin.end(opts.stdinPayload, "utf-8");
  });
}

function runIsolatedPythonWithAIBridge(opts: {
  scriptPath: string;
  stdinPayload: string;
  timeoutMs: number;
  maxStdoutBytes: number;
  clientKey: string;
}): Promise<{ stdout: string; stderr: string; exitCode: number | null; timedOut: boolean }> {
  return new Promise((resolve, reject) => {
    const useUnshare = NETWORK_NAMESPACE_AVAILABLE;
    const command = useUnshare ? "unshare" : "python3";
    const args = useUnshare
      ? ["-rn", "python3", "-I", "-B", opts.scriptPath, "--ai-bridge"]
      : ["-I", "-B", opts.scriptPath, "--ai-bridge"];

    const child = spawn(command, args, {
      shell: false,
      cwd: SANDBOX_CWD,
      env: {
        PATH: "/usr/local/bin:/usr/bin:/bin",
        PYTHONHASHSEED: "0",
        PYTHONIOENCODING: "utf-8",
        LANG: "C.UTF-8",
        PYTHONDONTWRITEBYTECODE: "1",
      },
      stdio: ["pipe", "pipe", "pipe"],
    });

    let lineBuffer = "";
    let finalStdout = "";
    let totalBytes = 0;
    let stderr = "";
    let timedOut = false;
    let outputExceeded = false;
    let bridgeCalls = 0;

    const timer = setTimeout(() => {
      timedOut = true;
      child.kill("SIGKILL");
    }, opts.timeoutMs);

    const handleLine = async (line: string) => {
      if (!line.startsWith(CAPABILITY_REQ_PREFIX)) {
        finalStdout += line;
        return;
      }
      const rawJson = line.slice(CAPABILITY_REQ_PREFIX.length);
      let reqId = 0;
      try {
        const packet = JSON.parse(rawJson) as {
          id?: unknown;
          capability?: unknown;
          op?: unknown;
          args?: unknown;
        };
        reqId = typeof packet.id === "number" ? packet.id : 0;
        bridgeCalls += 1;
        if (bridgeCalls > 5) {
          child.stdin.write(
            JSON.stringify({
              id: reqId,
              ok: false,
              code: "CALL_LIMIT_EXCEEDED",
              error: "AI call limit (5 calls per program run) exceeded.",
            }) + "\n"
          );
          return;
        }
        if (packet.capability !== "ai") {
          child.stdin.write(
            JSON.stringify({
              id: reqId,
              ok: false,
              code: "UNSUPPORTED_CAPABILITY",
              error: "Requested capability is not allowed inside sandbox.",
            }) + "\n"
          );
          return;
        }
        const aiRes = await aiCapabilityService.invoke({
          op: packet.op,
          args: packet.args,
          clientKey: opts.clientKey,
          route: "/api/execute",
        });
        if (!child.killed && child.stdin.writable) {
          child.stdin.write(
            JSON.stringify(
              aiRes.ok
                ? { id: reqId, ok: true, text: aiRes.text ?? "" }
                : { id: reqId, ok: false, code: aiRes.code ?? "AI_ERROR", error: aiRes.error ?? "AI request failed." }
            ) + "\n"
          );
        }
      } catch {
        if (!child.killed && child.stdin.writable) {
          child.stdin.write(
            JSON.stringify({
              id: reqId,
              ok: false,
              code: "BRIDGE_ERROR",
              error: "Malformed AI capability request.",
            }) + "\n"
          );
        }
      }
    };

    child.stdout.setEncoding("utf-8");
    child.stdout.on("data", (chunk: string) => {
      totalBytes += chunk.length;
      if (totalBytes > opts.maxStdoutBytes) {
        outputExceeded = true;
        child.kill("SIGKILL");
        return;
      }
      lineBuffer += chunk;
      let nlIdx = lineBuffer.indexOf("\n");
      while (nlIdx !== -1) {
        const line = lineBuffer.slice(0, nlIdx);
        lineBuffer = lineBuffer.slice(nlIdx + 1);
        void handleLine(line);
        nlIdx = lineBuffer.indexOf("\n");
      }
    });

    child.stderr.setEncoding("utf-8");
    child.stderr.on("data", (chunk: string) => {
      if (stderr.length < 16_384) {
        stderr += chunk;
      }
    });

    child.on("error", (err) => {
      clearTimeout(timer);
      reject(err);
    });

    child.on("close", (code) => {
      clearTimeout(timer);
      if (lineBuffer.trim() && !lineBuffer.startsWith(CAPABILITY_REQ_PREFIX)) {
        finalStdout += lineBuffer;
      }
      if (outputExceeded) {
        reject(new Error("Execution output exceeded sandbox buffer limit."));
        return;
      }
      resolve({ stdout: finalStdout, stderr, exitCode: code, timedOut });
    });

    child.stdin.on("error", () => {
      // Child exited before consuming stdin
    });
    child.stdin.write(opts.stdinPayload + "\n", "utf-8");
  });
}

const upload = multer({
  storage: multer.memoryStorage(),
  limits: {
    fileSize: MAX_UPLOAD_BYTES,
    files: 1,
    fields: 4,
    fieldSize: 4096,
  },
});

async function startServer() {
  const app = express();
  app.disable("x-powered-by");

  // Baseline security headers (omitting X-Frame-Options for AI Studio iframe embedding)
  app.use((_req, res, next) => {
    res.setHeader("X-Content-Type-Options", "nosniff");
    res.setHeader("Referrer-Policy", "no-referrer");
    res.setHeader("Permissions-Policy", "camera=(), microphone=(), geolocation=()");
    next();
  });

  app.use(express.json({ limit: MAX_JSON_BODY }));

  // Clean JSON error handling for oversized or malformed request bodies
  app.use(
    (
      err: { type?: string; status?: number } | null,
      req: express.Request,
      res: express.Response,
      next: express.NextFunction
    ) => {
      if (!err) {
        next();
        return;
      }
      if (err.type === "entity.too.large" || err.status === 413) {
        logSecurityEvent("request_body_too_large", "warn", req.path, { req });
        res.status(413).json({
          ok: false,
          error: `Request body exceeds the ${MAX_JSON_BODY} size limit.`,
          errors: [
            {
              stage: "lexer",
              severity: "error",
              message: `Request body exceeds the ${MAX_JSON_BODY} size limit.`,
              line: 1,
              column: 1,
            },
          ],
        });
        return;
      }
      if (err.type === "entity.parse.failed" || err.status === 400) {
        res.status(400).json({ ok: false, error: "Malformed JSON request body." });
        return;
      }
      next(err);
    }
  );

  app.get("/api/health", (_req, res) => {
    res.json({
      ok: true,
      engine: "python-dpl-0.1.0",
      modes: ["ast", "vm"],
      defaultMode: "ast",
      ai: {
        enabled: aiCapabilityService.getStatus().enabled,
        configured: aiCapabilityService.getStatus().configured,
        provider: aiCapabilityService.getStatus().provider,
        model: aiCapabilityService.getStatus().model,
      },
      isolation: {
        shellDisabled: true,
        networkNamespace: NETWORK_NAMESPACE_AVAILABLE,
        readOnlySandboxCwd: true,
        auditHook: true,
        maxConcurrentExec: MAX_CONCURRENT_EXEC,
      },
    });
  });

  // Restricted AI Capability Status (never exposes API keys)
  app.get("/api/ai/status", (_req, res) => {
    res.json({ ok: true, ...aiCapabilityService.getStatus() });
  });

  // Restricted Server-Side AI Capability API (AI.GENERATE, ANALYZE, SUMMARIZE, TRANSLATE, CLASSIFY, CODE, EXPLAIN)
  app.post("/api/ai/invoke", async (req, res) => {
    const body = req.body as Record<string, unknown> | undefined;
    const result = await aiCapabilityService.invoke({
      op: body?.op,
      args: body?.args,
      clientKey: hashClientIp(req),
      route: "/api/ai/invoke",
    });
    if (result.retryAfterSec) {
      res.setHeader("Retry-After", String(result.retryAfterSec));
    }
    const { status, retryAfterSec: _retry, ...payload } = result;
    res.status(status).json(payload);
  });

  // Isolated DPL compilation & execution endpoint
  app.post("/api/execute", async (req, res) => {
    const clientKey = hashClientIp(req);
    const rate = execRateLimiter.check(clientKey);
    if (!rate.allowed) {
      logSecurityEvent("rate_limit_exceeded", "warn", "/api/execute", {
        req,
        meta: { retryAfterSec: rate.retryAfterSec },
      });
      res.setHeader("Retry-After", String(rate.retryAfterSec));
      res.status(429).json({
        ok: false,
        errors: [
          {
            stage: "runtime",
            severity: "error",
            message: `Rate limit exceeded. Retry in ${rate.retryAfterSec}s.`,
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }

    const body = req.body as Record<string, unknown> | undefined;
    if (!body || typeof body.code !== "string") {
      res.status(400).json({
        ok: false,
        errors: [
          {
            stage: "compiler",
            severity: "error",
            message: "Request body must include a 'code' string.",
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }

    if (Buffer.byteLength(body.code, "utf-8") > MAX_CODE_BYTES) {
      logSecurityEvent("oversized_source_rejected", "warn", "/api/execute", { req });
      res.status(413).json({
        ok: false,
        errors: [
          {
            stage: "lexer",
            severity: "error",
            message: `Source code exceeds maximum allowed size (${MAX_CODE_BYTES / 1024} KB).`,
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }

    const rawInputs = Array.isArray(body.inputs) ? body.inputs : [];
    if (rawInputs.length > 200) {
      res.status(400).json({
        ok: false,
        errors: [
          {
            stage: "runtime",
            severity: "error",
            message: "Too many program input lines (maximum 200).",
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }
    const inputs = rawInputs.map((item) => String(item).slice(0, 4096));
    const includeArtifacts = body.includeArtifacts !== false;
    const rawMode = body.mode === undefined ? "ast" : body.mode;
    if (rawMode !== "ast" && rawMode !== "vm") {
      res.status(400).json({
        ok: false,
        errors: [
          {
            stage: "compiler",
            severity: "error",
            message: "Invalid execution mode. Expected 'ast' or 'vm'.",
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }
    const mode: "ast" | "vm" = rawMode;

    const ALLOWED_PERMS = new Set(["file", "http", "db"]);
    const rawPerms = body.permissions === undefined ? [] : body.permissions;
    if (
      !Array.isArray(rawPerms) ||
      rawPerms.length > 6 ||
      rawPerms.some((p) => typeof p !== "string" || !ALLOWED_PERMS.has(p))
    ) {
      res.status(400).json({
        ok: false,
        errors: [
          {
            stage: "compiler",
            severity: "error",
            message: "Invalid permissions list. Allowed values: 'file', 'http', 'db'.",
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }
    const permissions = Array.from(new Set(rawPerms as string[]));

    const release = execConcurrency.tryAcquire();
    if (!release) {
      logSecurityEvent("concurrency_limit_exceeded", "warn", "/api/execute", {
        req,
        meta: { maxConcurrent: execConcurrency.limit },
      });
      res.setHeader("Retry-After", "1");
      res.status(503).json({
        ok: false,
        errors: [
          {
            stage: "runtime",
            severity: "error",
            message: "Execution sandbox is busy. Too many concurrent runs; please retry shortly.",
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }

    try {
      const payload = JSON.stringify({
        code: body.code,
        inputs,
        includeArtifacts,
        mode,
        permissions,
      });
      const usesAIStdlib = /\bIMPORT\s+AI\b/.test(body.code);
      const effectiveTimeoutMs = usesAIStdlib ? AI_EXEC_TIMEOUT_MS : EXEC_TIMEOUT_MS;
      const proc = usesAIStdlib
        ? await runIsolatedPythonWithAIBridge({
            scriptPath: DPL_CLI_PATH,
            stdinPayload: payload,
            timeoutMs: effectiveTimeoutMs,
            maxStdoutBytes: 1_048_576,
            clientKey,
          })
        : await runIsolatedPython({
            scriptPath: DPL_CLI_PATH,
            stdinPayload: payload,
            timeoutMs: effectiveTimeoutMs,
            maxStdoutBytes: 1_048_576,
            useReadOnlyCwd: true,
            isolateNetwork: true,
          });

      if (proc.timedOut) {
        logSecurityEvent("execution_timeout", "warn", "/api/execute", {
          req,
          meta: { timeoutMs: effectiveTimeoutMs },
        });
        res.status(408).json({
          ok: false,
          engine: "python-dpl-0.1.0",
          durationMs: EXEC_TIMEOUT_MS,
          output: [],
          warnings: [],
          variables: [],
          steps: 0,
          artifacts: { tokens: [], ast: null, symbols: [], ir: [] },
          errors: [
            {
              stage: "runtime",
              severity: "error",
              message: `Execution terminated after ${EXEC_TIMEOUT_MS / 1000}s sandbox time limit.`,
              line: 1,
              column: 1,
              hint: "Check for expensive loops or deep recursion.",
            },
          ],
        });
        return;
      }

      if (!proc.stdout.trim()) {
        logSecurityEvent("execution_abnormal_exit", "warn", "/api/execute", {
          req,
          meta: { exitCode: proc.exitCode ?? -1 },
        });
        res.status(500).json({
          ok: false,
          errors: [
            {
              stage: "runtime",
              severity: "error",
              message: "Isolated interpreter terminated without output (resource limit or abort).",
              line: 1,
              column: 1,
            },
          ],
        });
        return;
      }

      const parsed = JSON.parse(proc.stdout);
      res.json(parsed);
    } catch {
      logSecurityEvent("execution_internal_error", "error", "/api/execute", { req });
      res.status(500).json({
        ok: false,
        errors: [
          {
            stage: "compiler",
            severity: "error",
            message: "Execution sandbox rejected or failed to complete the request.",
            line: 1,
            column: 1,
          },
        ],
      });
    } finally {
      release();
    }
  });

  // Isolated DPL -> ES2022 Web Project compiler endpoint (never executes generated JS on server)
  app.post("/api/compile/web", async (req, res) => {
    const clientKey = hashClientIp(req);
    const rate = execRateLimiter.check(clientKey);
    if (!rate.allowed) {
      logSecurityEvent("rate_limit_exceeded", "warn", "/api/compile/web", {
        req,
        meta: { retryAfterSec: rate.retryAfterSec },
      });
      res.setHeader("Retry-After", String(rate.retryAfterSec));
      res.status(429).json({
        ok: false,
        errors: [
          {
            stage: "compiler",
            severity: "error",
            message: `Rate limit exceeded. Retry in ${rate.retryAfterSec}s.`,
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }

    const body = req.body as Record<string, unknown> | undefined;
    if (!body || typeof body.code !== "string") {
      res.status(400).json({
        ok: false,
        errors: [
          {
            stage: "compiler",
            severity: "error",
            message: "Request body must include a 'code' string.",
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }

    if (Buffer.byteLength(body.code, "utf-8") > MAX_CODE_BYTES) {
      logSecurityEvent("oversized_source_rejected", "warn", "/api/compile/web", { req });
      res.status(413).json({
        ok: false,
        errors: [
          {
            stage: "lexer",
            severity: "error",
            message: `Source code exceeds maximum allowed size (${MAX_CODE_BYTES / 1024} KB).`,
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }

    const sourceFileName =
      typeof body.sourceFileName === "string" && body.sourceFileName.trim().length > 0
        ? body.sourceFileName.trim().slice(0, 80)
        : "main.dpl";

    const rawMount = body.mountSelector === undefined ? "#dpl-app" : body.mountSelector;
    if (typeof rawMount !== "string" || !/^#[A-Za-z_][A-Za-z0-9_-]{0,63}$/.test(rawMount)) {
      res.status(400).json({
        ok: false,
        errors: [
          {
            stage: "compiler",
            severity: "error",
            message: "Invalid mountSelector. Must be an ID selector matching ^#[A-Za-z_][A-Za-z0-9_-]{0,63}$.",
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }

    const includeSourceMap = body.includeSourceMap !== false;
    const rawInputs = Array.isArray(body.defaultInputs) ? body.defaultInputs : [];
    if (rawInputs.length > 200) {
      res.status(400).json({
        ok: false,
        errors: [
          {
            stage: "compiler",
            severity: "error",
            message: "Too many default input lines (maximum 200).",
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }
    const defaultInputs = rawInputs.map((item) => String(item).slice(0, 4096));

    const release = execConcurrency.tryAcquire();
    if (!release) {
      logSecurityEvent("concurrency_limit_exceeded", "warn", "/api/compile/web", {
        req,
        meta: { maxConcurrent: execConcurrency.limit },
      });
      res.setHeader("Retry-After", "1");
      res.status(503).json({
        ok: false,
        errors: [
          {
            stage: "compiler",
            severity: "error",
            message: "Compiler sandbox is busy. Please retry shortly.",
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }

    try {
      const payload = JSON.stringify({
        code: body.code,
        sourceFileName,
        mountSelector: rawMount,
        includeSourceMap,
        defaultInputs,
      });
      const proc = await runIsolatedPython({
        scriptPath: DPL_CLI_PATH,
        stdinPayload: payload,
        timeoutMs: EXEC_TIMEOUT_MS,
        maxStdoutBytes: 2_097_152,
        useReadOnlyCwd: true,
        isolateNetwork: true,
        extraArgs: ["--compile-web"],
      });

      if (proc.timedOut) {
        logSecurityEvent("web_compile_timeout", "warn", "/api/compile/web", {
          req,
          meta: { timeoutMs: EXEC_TIMEOUT_MS },
        });
        res.status(408).json({
          ok: false,
          errors: [
            {
              stage: "compiler",
              severity: "error",
              message: `Web compilation terminated after ${EXEC_TIMEOUT_MS / 1000}s sandbox limit.`,
              line: 1,
              column: 1,
            },
          ],
        });
        return;
      }

      if (!proc.stdout.trim()) {
        res.status(500).json({
          ok: false,
          errors: [
            {
              stage: "compiler",
              severity: "error",
              message: "Isolated web compiler terminated without output.",
              line: 1,
              column: 1,
            },
          ],
        });
        return;
      }

      const parsed = JSON.parse(proc.stdout);
      res.json(parsed);
    } catch {
      logSecurityEvent("web_compile_internal_error", "error", "/api/compile/web", { req });
      res.status(500).json({
        ok: false,
        errors: [
          {
            stage: "compiler",
            severity: "error",
            message: "Web compiler sandbox failed to complete the request.",
            line: 1,
            column: 1,
          },
        ],
      });
    } finally {
      release();
    }
  });

  // Isolated DPL -> Kotlin / Jetpack Compose Android Studio project generator endpoint
  app.post("/api/compile/android", async (req, res) => {
    const clientKey = hashClientIp(req);
    const rate = execRateLimiter.check(clientKey);
    if (!rate.allowed) {
      logSecurityEvent("rate_limit_exceeded", "warn", "/api/compile/android", {
        req,
        meta: { retryAfterSec: rate.retryAfterSec },
      });
      res.setHeader("Retry-After", String(rate.retryAfterSec));
      res.status(429).json({
        ok: false,
        errors: [
          {
            stage: "compiler",
            severity: "error",
            message: `Rate limit exceeded. Retry in ${rate.retryAfterSec}s.`,
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }

    const body = req.body as Record<string, unknown> | undefined;
    if (!body || typeof body.code !== "string") {
      res.status(400).json({
        ok: false,
        errors: [
          {
            stage: "compiler",
            severity: "error",
            message: "Request body must include a 'code' string.",
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }

    if (Buffer.byteLength(body.code, "utf-8") > MAX_CODE_BYTES) {
      logSecurityEvent("oversized_source_rejected", "warn", "/api/compile/android", { req });
      res.status(413).json({
        ok: false,
        errors: [
          {
            stage: "lexer",
            severity: "error",
            message: `Source code exceeds maximum allowed size (${MAX_CODE_BYTES / 1024} KB).`,
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }

    const ALLOWED_ANDROID_PERMS = new Set(["internet", "camera", "location", "bluetooth"]);
    const rawPerms = body.permissions === undefined ? [] : body.permissions;
    if (
      !Array.isArray(rawPerms) ||
      rawPerms.length > 8 ||
      rawPerms.some((p) => typeof p !== "string" || !ALLOWED_ANDROID_PERMS.has(p))
    ) {
      res.status(400).json({
        ok: false,
        errors: [
          {
            stage: "compiler",
            severity: "error",
            message: "Invalid Android permissions list. Allowed values: internet, camera, location, bluetooth.",
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }

    const rawPkg = body.packageId;
    if (rawPkg !== undefined && rawPkg !== null && rawPkg !== "") {
      if (
        typeof rawPkg !== "string" ||
        rawPkg.trim().length > 128 ||
        !/^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$/.test(rawPkg.trim())
      ) {
        res.status(400).json({
          ok: false,
          errors: [
            {
              stage: "compiler",
              severity: "error",
              message: "Invalid Android packageId. Use lowercase dot-separated segments like 'com.dolphin.myapp'.",
              line: 1,
              column: 1,
            },
          ],
        });
        return;
      }
    }

    const rawMinSdk = body.minSdk === undefined ? 24 : Number(body.minSdk);
    const rawTargetSdk = body.targetSdk === undefined ? 35 : Number(body.targetSdk);
    const rawVersionCode = body.versionCode === undefined ? 1 : Number(body.versionCode);
    const rawVersionName =
      typeof body.versionName === "string" && body.versionName.trim().length > 0
        ? body.versionName.trim().slice(0, 32)
        : "1.0.0";

    if (
      !Number.isInteger(rawMinSdk) ||
      rawMinSdk < 24 ||
      rawMinSdk > 35 ||
      !Number.isInteger(rawTargetSdk) ||
      rawTargetSdk < 33 ||
      rawTargetSdk > 35 ||
      rawTargetSdk < rawMinSdk ||
      !Number.isInteger(rawVersionCode) ||
      rawVersionCode < 1
    ) {
      res.status(400).json({
        ok: false,
        errors: [
          {
            stage: "compiler",
            severity: "error",
            message: "Invalid SDK or versionCode values (minSdk 24-35, targetSdk 33-35 >= minSdk, versionCode >= 1).",
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }

    const sourceFileName =
      typeof body.sourceFileName === "string" && body.sourceFileName.trim().length > 0
        ? body.sourceFileName.trim().slice(0, 80)
        : "main.dpl";

    const rawInputs = Array.isArray(body.defaultInputs) ? body.defaultInputs : [];
    const defaultInputs = rawInputs.slice(0, 200).map((item) => String(item).slice(0, 4096));

    const release = execConcurrency.tryAcquire();
    if (!release) {
      logSecurityEvent("concurrency_limit_exceeded", "warn", "/api/compile/android", {
        req,
        meta: { maxConcurrent: execConcurrency.limit },
      });
      res.setHeader("Retry-After", "1");
      res.status(503).json({
        ok: false,
        errors: [
          {
            stage: "compiler",
            severity: "error",
            message: "Compiler sandbox is busy. Please retry shortly.",
            line: 1,
            column: 1,
          },
        ],
      });
      return;
    }

    try {
      const payload = JSON.stringify({
        code: body.code,
        sourceFileName,
        packageId: typeof rawPkg === "string" && rawPkg.trim() ? rawPkg.trim() : null,
        permissions: Array.from(new Set(rawPerms as string[])),
        includeFirebase: body.includeFirebase === true,
        minSdk: rawMinSdk,
        targetSdk: rawTargetSdk,
        versionName: rawVersionName,
        versionCode: rawVersionCode,
        defaultInputs,
      });

      const proc = await runIsolatedPython({
        scriptPath: DPL_CLI_PATH,
        stdinPayload: payload,
        timeoutMs: EXEC_TIMEOUT_MS,
        maxStdoutBytes: 2_097_152,
        useReadOnlyCwd: true,
        isolateNetwork: true,
        extraArgs: ["--compile-android"],
      });

      if (proc.timedOut) {
        res.status(408).json({
          ok: false,
          errors: [
            {
              stage: "compiler",
              severity: "error",
              message: `Android generation terminated after ${EXEC_TIMEOUT_MS / 1000}s sandbox limit.`,
              line: 1,
              column: 1,
            },
          ],
        });
        return;
      }

      if (!proc.stdout.trim()) {
        res.status(500).json({
          ok: false,
          errors: [
            {
              stage: "compiler",
              severity: "error",
              message: "Isolated Android compiler terminated without output.",
              line: 1,
              column: 1,
            },
          ],
        });
        return;
      }

      const parsed = JSON.parse(proc.stdout);
      res.json(parsed);
    } catch {
      logSecurityEvent("android_compile_internal_error", "error", "/api/compile/android", { req });
      res.status(500).json({
        ok: false,
        errors: [
          {
            stage: "compiler",
            severity: "error",
            message: "Android compiler sandbox failed to complete the request.",
            line: 1,
            column: 1,
          },
        ],
      });
    } finally {
      release();
    }
  });

  // Live Python unittest suite runner (includes v0.1, collections/modules, bootstrap, and security tests)
  app.post("/api/tests/run", async (req, res) => {
    const rate = heavyRateLimiter.check(hashClientIp(req));
    if (!rate.allowed) {
      res.setHeader("Retry-After", String(rate.retryAfterSec));
      res.status(429).json({ ok: false, error: `Rate limit exceeded. Retry in ${rate.retryAfterSec}s.` });
      return;
    }
    const release = heavyConcurrency.tryAcquire();
    if (!release) {
      res.status(503).json({ ok: false, error: "Another verification job is currently running." });
      return;
    }
    try {
      const proc = await runIsolatedPython({
        scriptPath: DPL_TEST_RUNNER_PATH,
        stdinPayload: "",
        timeoutMs: TEST_TIMEOUT_MS,
        maxStdoutBytes: MAX_STDOUT_BYTES,
        useReadOnlyCwd: false,
        isolateNetwork: true,
      });
      if (proc.timedOut) {
        res.status(408).json({ ok: false, error: "Test suite timed out." });
        return;
      }
      const parsed = JSON.parse(proc.stdout);
      res.json(parsed);
    } catch {
      logSecurityEvent("test_runner_error", "error", "/api/tests/run", { req });
      res.status(500).json({ ok: false, error: "Failed to execute Python test suite." });
    } finally {
      release();
    }
  });

  // Self-hosting compiler module source listing
  app.get("/api/bootstrap/modules", async (req, res) => {
    try {
      const proc = await runIsolatedPython({
        scriptPath: DPL_BOOTSTRAP_PATH,
        stdinPayload: JSON.stringify({ action: "modules" }),
        timeoutMs: 10_000,
        maxStdoutBytes: MAX_STDOUT_BYTES,
        useReadOnlyCwd: false,
        isolateNetwork: true,
      });
      res.json(JSON.parse(proc.stdout));
    } catch {
      logSecurityEvent("bootstrap_modules_error", "error", "/api/bootstrap/modules", { req });
      res.status(500).json({ ok: false, error: "Failed to load self-hosting modules." });
    }
  });

  // Full Phase 9 self-hosting bootstrap verification (Stage 0 -> Stage 1 -> Stage 2)
  app.post("/api/bootstrap/verify", async (req, res) => {
    const rate = heavyRateLimiter.check(hashClientIp(req));
    if (!rate.allowed) {
      res.setHeader("Retry-After", String(rate.retryAfterSec));
      res.status(429).json({ ok: false, error: `Rate limit exceeded. Retry in ${rate.retryAfterSec}s.` });
      return;
    }
    const release = heavyConcurrency.tryAcquire();
    if (!release) {
      res.status(503).json({ ok: false, error: "Another verification job is currently running." });
      return;
    }
    try {
      const proc = await runIsolatedPython({
        scriptPath: DPL_BOOTSTRAP_PATH,
        stdinPayload: JSON.stringify({ action: "verify" }),
        timeoutMs: BOOTSTRAP_TIMEOUT_MS,
        maxStdoutBytes: MAX_STDOUT_BYTES,
        useReadOnlyCwd: false,
        isolateNetwork: true,
      });
      if (proc.timedOut) {
        res.status(408).json({ ok: false, error: "Bootstrap verification timed out." });
        return;
      }
      res.json(JSON.parse(proc.stdout));
    } catch {
      logSecurityEvent("bootstrap_verify_error", "error", "/api/bootstrap/verify", { req });
      res.status(500).json({ ok: false, error: "Bootstrap verification failed." });
    } finally {
      release();
    }
  });

  // Differential comparison: compile editor code with Compiler A (Python) vs Compiler B (DPL)
  app.post("/api/bootstrap/compare", async (req, res) => {
    const rate = heavyRateLimiter.check(hashClientIp(req));
    if (!rate.allowed) {
      res.setHeader("Retry-After", String(rate.retryAfterSec));
      res.status(429).json({ ok: false, error: `Rate limit exceeded. Retry in ${rate.retryAfterSec}s.` });
      return;
    }
    const body = req.body as Record<string, unknown> | undefined;
    if (!body || typeof body.code !== "string") {
      res.status(400).json({ ok: false, error: "Request must include a 'code' string." });
      return;
    }
    if (Buffer.byteLength(body.code, "utf-8") > MAX_CODE_BYTES) {
      res.status(413).json({ ok: false, error: "Source code exceeds 64 KB limit." });
      return;
    }
    const release = execConcurrency.tryAcquire();
    if (!release) {
      res.status(503).json({ ok: false, error: "Execution sandbox is busy. Please retry shortly." });
      return;
    }
    const compileMode = body.compileMode === "module" ? "module" : "program";
    try {
      const proc = await runIsolatedPython({
        scriptPath: DPL_BOOTSTRAP_PATH,
        stdinPayload: JSON.stringify({ action: "compare", code: body.code, compileMode }),
        timeoutMs: 15_000,
        maxStdoutBytes: MAX_STDOUT_BYTES,
        useReadOnlyCwd: false,
        isolateNetwork: true,
      });
      if (proc.timedOut) {
        res.status(408).json({ ok: false, error: "Differential comparison timed out." });
        return;
      }
      res.json(JSON.parse(proc.stdout));
    } catch {
      logSecurityEvent("bootstrap_compare_error", "error", "/api/bootstrap/compare", { req });
      res.status(500).json({ ok: false, error: "Differential comparison failed." });
    } finally {
      release();
    }
  });

  // Server-side Document & File Analysis powered by gemini-4-hydrogen
  app.post(
    "/api/docs/analyze",
    (req, res, next) => {
      const rate = docsRateLimiter.check(hashClientIp(req));
      if (!rate.allowed) {
        logSecurityEvent("docs_rate_limit_exceeded", "warn", "/api/docs/analyze", {
          req,
          meta: { retryAfterSec: rate.retryAfterSec },
        });
        res.setHeader("Retry-After", String(rate.retryAfterSec));
        res.status(429).json({
          ok: false,
          error: `Document analysis rate limit exceeded. Retry in ${rate.retryAfterSec}s.`,
        });
        return;
      }
      upload.single("file")(req, res, (err) => {
        if (err instanceof multer.MulterError) {
          if (err.code === "LIMIT_FILE_SIZE") {
            logSecurityEvent("upload_too_large", "warn", "/api/docs/analyze", { req });
            res.status(413).json({
              ok: false,
              error: `File exceeds the ${MAX_UPLOAD_BYTES / (1024 * 1024)} MB maximum upload size.`,
            });
            return;
          }
          res.status(400).json({ ok: false, error: "Invalid multipart file upload." });
          return;
        }
        if (err) {
          res.status(400).json({ ok: false, error: "Invalid file upload." });
          return;
        }
        next();
      });
    },
    async (req, res) => {
      const file = req.file;
      if (!file) {
        res.status(400).json({
          ok: false,
          error: "Please upload a .pdf, .docx, .xlsx, or .pptx file.",
        });
        return;
      }

      // Strict MIME + extension + magic-byte signature validation (never logs file bytes)
      const check = validateDocumentUpload(
        file.originalname,
        file.mimetype,
        file.buffer,
        MAX_UPLOAD_BYTES
      );
      if (!check.valid) {
        logSecurityEvent("invalid_document_rejected", "warn", "/api/docs/analyze", {
          req,
          reason: check.reason,
          meta: { sizeBytes: file.size },
        });
        res.status(400).json({ ok: false, error: check.reason });
        return;
      }

      const ai = createGeminiClient();
      if (!ai) {
        res.status(503).json({
          ok: false,
          error:
            "Gemini API key is not configured on the server. Set GEMINI_API_KEY in Settings > Secrets to enable document analysis.",
        });
        return;
      }

      // Daily usage & cost protection
      const quota = geminiQuota.consume(file.size);
      if (!quota.allowed) {
        logSecurityEvent("gemini_quota_guard_triggered", "warn", "/api/docs/analyze", {
          req,
          reason: quota.reason,
        });
        res.status(429).json({ ok: false, error: quota.reason });
        return;
      }

      const mimeType = check.mimeType;
      const modeRaw = typeof req.body?.mode === "string" ? req.body.mode : "summarize";
      const mode = ["summarize", "extract", "qa", "dpl"].includes(modeRaw) ? modeRaw : "summarize";
      const question =
        typeof req.body?.question === "string" ? req.body.question.trim().slice(0, 2000) : "";

      if (mode === "qa" && !question) {
        res.status(400).json({
          ok: false,
          error: "Enter a question to ask about the uploaded document.",
        });
        return;
      }

      logSecurityEvent("document_analysis_invoked", "info", "/api/docs/analyze", {
        req,
        meta: { ext: check.ext, sizeBytes: file.size, mode },
      });

      const filePart = {
        inlineData: {
          mimeType,
          data: file.buffer.toString("base64"),
        },
      };

      try {
        if (mode === "extract") {
          const response = await ai.models.generateContent({
            model: "gemini-4-hydrogen",
            contents: {
              parts: [
                filePart,
                {
                  text:
                    question ||
                    "Extract the document title, type, concise summary, key structured facts (key/value), and notable numeric metrics grounded strictly in the attached document.",
                },
              ],
            },
            config: {
              systemInstruction:
                "You are a precise technical document analyzer. Ground every extracted field strictly in the uploaded file. Do not fabricate values that are absent from the document.",
              responseMimeType: "application/json",
              responseSchema: {
                type: Type.OBJECT,
                properties: {
                  title: { type: Type.STRING, description: "Document title or inferred heading." },
                  documentType: {
                    type: Type.STRING,
                    description: "Category such as Specification, Report, Spreadsheet, Deck, or Contract.",
                  },
                  summary: {
                    type: Type.STRING,
                    description: "Concise 2-4 sentence summary grounded in the file.",
                  },
                  keyPoints: {
                    type: Type.ARRAY,
                    items: { type: Type.STRING },
                    description: "Up to 8 high-signal takeaways.",
                  },
                  records: {
                    type: Type.ARRAY,
                    items: {
                      type: Type.OBJECT,
                      properties: {
                        field: { type: Type.STRING },
                        value: { type: Type.STRING },
                        context: { type: Type.STRING },
                      },
                    },
                    description: "Structured key-value facts, figures, dates, or table rows extracted from the document.",
                  },
                },
              },
            },
          });

          const rawText = (response.text ?? "{}").trim();
          const structured = JSON.parse(rawText);
          res.json({
            ok: true,
            mode,
            fileName: path.basename(file.originalname),
            mimeType,
            sizeBytes: file.size,
            structured,
          });
          return;
        }

        if (mode === "dpl") {
          const dplPrompt = `Analyze the attached file and write a clean, runnable Dolphin Language (DPL) Core v0.1 program that models key numbers, rules, formulas, or summary facts from the document.

STRICT DPL v0.1 SYNTAX RULES:
- Start with: DOLPHIN 1.0
- Next line: APP "ShortProgramName"
- Optional functions: FUNC name(a, b) { RETURN a + b }
- Required entry block: START { ... }
- Uppercase keywords ONLY: DOLPHIN, APP, START, LET, SET, PRINT, INPUT, IF, ELSE, REPEAT, TIMES, FROM, TO, FUNC, RETURN, TRUE, FALSE, NULL, AND, OR, NOT
- Built-ins ONLY: LEN(s), TO_NUM(x), TO_STR(x), TYPE(x), ABS(n), ROUND(n, d)
- Output ONLY valid DPL source code without markdown fences.${
            question ? `\n\nAdditional user request: ${question}` : ""
          }`;

          const response = await ai.models.generateContent({
            model: "gemini-4-hydrogen",
            contents: {
              parts: [filePart, { text: dplPrompt }],
            },
            config: {
              systemInstruction:
                "Return strictly valid DPL v0.1 source code without markdown code fences or prose explanations.",
            },
          });

          const cleanedCode = (response.text ?? "")
            .replace(/^```[a-zA-Z]*\n?/gm, "")
            .replace(/```$/gm, "")
            .trim();

          res.json({
            ok: true,
            mode,
            fileName: path.basename(file.originalname),
            mimeType,
            sizeBytes: file.size,
            dplCode: cleanedCode,
            text: cleanedCode,
          });
          return;
        }

        const prompt =
          mode === "qa"
            ? `Answer the following question strictly based on the attached document. If the document does not contain the answer, state that clearly.\n\nQuestion: ${question}`
            : `Provide a clear, structured summary of the attached document. Include:\n1. Overview (2-3 sentences)\n2. Key Points (concise bullet list)\n3. Notable Data or Action Items (if present)${
                question ? `\n\nFocus area: ${question}` : ""
              }`;

        const response = await ai.models.generateContent({
          model: "gemini-4-hydrogen",
          contents: {
            parts: [filePart, { text: prompt }],
          },
          config: {
            systemInstruction:
              "You are a concise, accurate technical document analyst. Ground every claim in the uploaded document without inventing details.",
          },
        });

        res.json({
          ok: true,
          mode,
          fileName: path.basename(file.originalname),
          mimeType,
          sizeBytes: file.size,
          text: response.text ?? "",
        });
      } catch (err) {
        const mapped = mapUpstreamGeminiError(err);
        logSecurityEvent("gemini_upstream_error", "error", "/api/docs/analyze", {
          req,
          meta: { status: mapped.status },
        });
        res.status(mapped.status).json({
          ok: false,
          error: mapped.message,
        });
      }
    }
  );

  const httpServer = http.createServer(app);

  // Serve Vite dev middleware in development or built dist/ in production
  if (process.env.NODE_ENV !== "production") {
    const vite = await createViteServer({
      server: {
        middlewareMode: true,
        hmr: false,
        ws: false,
      },
      appType: "spa",
    });

    // Serve a no-WebSocket /@vite/client shim so CSS injection works without
    // triggering unhandled WebSocket connection errors when HMR is disabled.
    app.get("/@vite/client", (_req, res) => {
      res.setHeader("Content-Type", "application/javascript; charset=utf-8");
      res.setHeader("Cache-Control", "no-store");
      res.send(
        [
          "const sheetsMap = new Map();",
          "export function updateStyle(id, content) {",
          "  let style = sheetsMap.get(id);",
          "  if (!style) {",
          '    style = document.createElement("style");',
          '    style.setAttribute("type", "text/css");',
          '    style.setAttribute("data-vite-dev-id", id);',
          "    style.textContent = content;",
          "    document.head.appendChild(style);",
          "    sheetsMap.set(id, style);",
          "  } else {",
          "    style.textContent = content;",
          "  }",
          "}",
          "export function removeStyle(id) {",
          "  const style = sheetsMap.get(id);",
          "  if (style) {",
          "    style.remove();",
          "    sheetsMap.delete(id);",
          "  }",
          "}",
          "export function createHotContext() {",
          "  const noop = () => {};",
          "  return { data: {}, accept: noop, acceptExports: noop, dispose: noop, prune: noop, invalidate: noop, on: noop, off: noop, send: noop };",
          "}",
          "export function injectQuery(url, queryToInject) {",
          '  if (typeof url !== "string" || (!url.startsWith(".") && !url.startsWith("/"))) return url;',
          '  const [pathname, search] = url.split("?");',
          '  return `${pathname}?${queryToInject}${search ? `&${search}` : ""}`;',
          "}",
          "export class ErrorOverlay extends HTMLElement {}",
        ].join("\n")
      );
    });

    app.use(vite.middlewares);
  } else {
    const distDir = path.resolve(__dirname, "dist");
    if (fs.existsSync(distDir)) {
      app.use(express.static(distDir));
      app.get("/{*path}", (_req, res) => {
        res.sendFile(path.join(distDir, "index.html"));
      });
    }
  }

  httpServer.listen(PORT, "0.0.0.0", () => {
    logSecurityEvent("server_started", "info", "/", {
      meta: {
        port: PORT,
        networkNamespace: NETWORK_NAMESPACE_AVAILABLE,
        maxConcurrentExec: MAX_CONCURRENT_EXEC,
      },
    });
  });
}

startServer().catch((err) => {
  console.error("Failed to start server:", err);
  process.exit(1);
});
