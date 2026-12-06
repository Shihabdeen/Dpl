import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import type { Request } from "express";

// --- 1. Privacy-Safe Structured Security Event Logger ---
// Strictly omits API keys, document bytes, DPL source code, and stdin payloads.

export type SecuritySeverity = "info" | "warn" | "error";

export interface SecurityEvent {
  timestamp: string;
  event: string;
  severity: SecuritySeverity;
  route: string;
  clientHash?: string;
  reason?: string;
  meta?: Record<string, string | number | boolean>;
}

const LOG_SALT = crypto.randomBytes(16).toString("hex");

export function hashClientIp(req: Request): string {
  const forwarded = req.headers["x-forwarded-for"];
  const rawIp =
    (typeof forwarded === "string" ? forwarded.split(",")[0].trim() : undefined) ||
    req.socket?.remoteAddress ||
    "unknown";
  return crypto.createHash("sha256").update(`${LOG_SALT}:${rawIp}`).digest("hex").slice(0, 12);
}

export function logSecurityEvent(
  event: string,
  severity: SecuritySeverity,
  route: string,
  details?: {
    req?: Request;
    reason?: string;
    meta?: Record<string, string | number | boolean>;
  }
): void {
  const entry: SecurityEvent = {
    timestamp: new Date().toISOString(),
    event,
    severity,
    route,
    ...(details?.req ? { clientHash: hashClientIp(details.req) } : {}),
    ...(details?.reason ? { reason: sanitizeErrorMessage(details.reason) } : {}),
    ...(details?.meta ? { meta: details.meta } : {}),
  };
  const line = `[SECURITY] ${JSON.stringify(entry)}`;
  if (severity === "error") {
    console.error(line);
  } else if (severity === "warn") {
    console.warn(line);
  } else {
    console.info(line);
  }
}

// --- 2. Secret-Safe Error Sanitizer ---

const SECRET_PATTERNS: RegExp[] = [
  /AIza[0-9A-Za-z_-]{20,}/g,
  /sk-[0-9A-Za-z_-]{16,}/g,
  /ghp_[0-9A-Za-z]{20,}/g,
  /Bearer\s+[0-9A-Za-z._-]{12,}/gi,
  /(api[_-]?key|token|secret|password)\s*[:=]\s*['"]?[^\s'",;}{]+/gi,
];

export function sanitizeErrorMessage(raw: string): string {
  let out = raw;
  const activeKey = process.env.GEMINI_API_KEY;
  if (activeKey && activeKey.length >= 8 && activeKey !== "MY_GEMINI_API_KEY") {
    out = out.split(activeKey).join("[REDACTED]");
  }
  for (const pat of SECRET_PATTERNS) {
    out = out.replace(pat, "[REDACTED]");
  }
  return out.slice(0, 300);
}

export function mapUpstreamGeminiError(err: unknown): { status: number; message: string } {
  const raw = err instanceof Error ? err.message : String(err ?? "");
  const upper = raw.toUpperCase();
  if (upper.includes("API_KEY_INVALID") || upper.includes("PERMISSION_DENIED") || upper.includes("403")) {
    return {
      status: 503,
      message:
        "Document analysis authentication failed. Check the configured API key in Settings > Secrets.",
    };
  }
  if (upper.includes("RESOURCE_EXHAUSTED") || upper.includes("429")) {
    return {
      status: 429,
      message: "Upstream Gemini API quota reached. Please retry later or check your quota settings.",
    };
  }
  if (upper.includes("NOT_FOUND") || upper.includes("404")) {
    return {
      status: 502,
      message: "Configured document analysis model is currently unavailable.",
    };
  }
  if (upper.includes("INVALID_ARGUMENT") || upper.includes("400")) {
    return {
      status: 400,
      message: "The uploaded document could not be processed. Verify the file is valid and uncorrupted.",
    };
  }
  return {
    status: 502,
    message: "Document analysis service encountered an upstream error. Please try again.",
  };
}

// --- 3. Process Concurrency Limiter ---

export class ConcurrencyLimiter {
  private active = 0;

  constructor(private readonly maxConcurrent: number) {}

  get current(): number {
    return this.active;
  }

  get limit(): number {
    return this.maxConcurrent;
  }

  tryAcquire(): (() => void) | null {
    if (this.active >= this.maxConcurrent) {
      return null;
    }
    this.active += 1;
    let released = false;
    return () => {
      if (!released) {
        released = true;
        this.active = Math.max(0, this.active - 1);
      }
    };
  }
}

// --- 4. Sliding-Window Per-Client Rate Limiter ---

export class SlidingWindowRateLimiter {
  private readonly hits = new Map<string, number[]>();

  constructor(
    private readonly maxRequests: number,
    private readonly windowMs: number
  ) {}

  check(key: string, now = Date.now()): { allowed: boolean; retryAfterSec: number; remaining: number } {
    const cutoff = now - this.windowMs;
    const prev = this.hits.get(key);
    const recent = prev ? prev.filter((ts) => ts > cutoff) : [];

    if (recent.length >= this.maxRequests) {
      const oldest = recent[0];
      const retryAfterSec = Math.max(1, Math.ceil((oldest + this.windowMs - now) / 1000));
      this.hits.set(key, recent);
      return { allowed: false, retryAfterSec, remaining: 0 };
    }

    recent.push(now);
    this.hits.set(key, recent);

    // Periodic bound on map size to avoid memory growth from many distinct IPs
    if (this.hits.size > 4096) {
      for (const [k, list] of this.hits.entries()) {
        if (list.length === 0 || list[list.length - 1] <= cutoff) {
          this.hits.delete(k);
        }
      }
    }

    return {
      allowed: true,
      retryAfterSec: 0,
      remaining: Math.max(0, this.maxRequests - recent.length),
    };
  }
}

// --- 5. Gemini API Daily Usage & Cost Guard ---

export class GeminiQuotaGuard {
  private dayKey = "";
  private requestCount = 0;
  private totalBytes = 0;

  constructor(
    private readonly maxDailyRequests: number,
    private readonly maxDailyBytes: number
  ) {}

  private resetIfNewDay(now = new Date()): void {
    const key = now.toISOString().slice(0, 10);
    if (key !== this.dayKey) {
      this.dayKey = key;
      this.requestCount = 0;
      this.totalBytes = 0;
    }
  }

  consume(bytes: number): { allowed: boolean; reason?: string } {
    this.resetIfNewDay();
    if (this.requestCount + 1 > this.maxDailyRequests) {
      return {
        allowed: false,
        reason: `Daily document analysis request limit (${this.maxDailyRequests}) reached.`,
      };
    }
    if (this.totalBytes + bytes > this.maxDailyBytes) {
      return {
        allowed: false,
        reason: `Daily document analysis volume limit (${Math.round(this.maxDailyBytes / (1024 * 1024))} MB) reached.`,
      };
    }
    this.requestCount += 1;
    this.totalBytes += bytes;
    return { allowed: true };
  }

  snapshot(): { requests: number; maxRequests: number; bytes: number; maxBytes: number } {
    this.resetIfNewDay();
    return {
      requests: this.requestCount,
      maxRequests: this.maxDailyRequests,
      bytes: this.totalBytes,
      maxBytes: this.maxDailyBytes,
    };
  }
}

// --- 6. Document MIME & Magic-Byte File Signature Validator ---

export const ALLOWED_DOC_MIME_BY_EXT: Record<string, string> = {
  ".pdf": "application/pdf",
  ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
};

const OOXML_REQUIRED_MARKER: Record<string, string> = {
  ".docx": "word/",
  ".xlsx": "xl/",
  ".pptx": "ppt/",
};

const ALLOWED_MIME_SET = new Set([
  ...Object.values(ALLOWED_DOC_MIME_BY_EXT),
  "application/octet-stream", // Some browsers/CLI clients send octet-stream; magic bytes still required!
]);

const PDF_MAGIC = Buffer.from([0x25, 0x50, 0x44, 0x46, 0x2d]); // %PDF-
const ZIP_MAGIC = Buffer.from([0x50, 0x4b, 0x03, 0x04]); // PK\x03\x04
const EXECUTABLE_PREFIXES = [
  Buffer.from([0x4d, 0x5a]), // MZ (PE/EXE)
  Buffer.from([0x7f, 0x45, 0x4c, 0x46]), // \x7fELF
  Buffer.from([0x23, 0x21]), // #! (shell script)
];

export function validateDocumentUpload(
  originalName: string,
  clientMime: string,
  buffer: Buffer,
  maxBytes: number
): { valid: true; mimeType: string; ext: string } | { valid: false; reason: string } {
  const safeName = path.basename(originalName || "");
  const ext = path.extname(safeName).toLowerCase();
  const canonicalMime = ALLOWED_DOC_MIME_BY_EXT[ext];

  if (!canonicalMime) {
    return {
      valid: false,
      reason: "Unsupported file format. Accepted formats: .pdf, .docx, .xlsx, .pptx.",
    };
  }

  if (clientMime && !ALLOWED_MIME_SET.has(clientMime.toLowerCase())) {
    return {
      valid: false,
      reason: `Rejected mismatched MIME type '${clientMime.slice(0, 80)}' for ${ext} file.`,
    };
  }

  if (!buffer || buffer.length === 0) {
    return { valid: false, reason: "Uploaded file is empty." };
  }

  if (buffer.length > maxBytes) {
    return {
      valid: false,
      reason: `File exceeds the ${Math.round(maxBytes / (1024 * 1024))} MB maximum upload size.`,
    };
  }

  for (const bad of EXECUTABLE_PREFIXES) {
    if (buffer.subarray(0, bad.length).equals(bad)) {
      return { valid: false, reason: "Executable or script signatures are not permitted." };
    }
  }

  if (ext === ".pdf") {
    if (buffer.length < PDF_MAGIC.length || !buffer.subarray(0, PDF_MAGIC.length).equals(PDF_MAGIC)) {
      return {
        valid: false,
        reason: "File signature check failed: .pdf file must begin with a valid '%PDF-' header.",
      };
    }
    return { valid: true, mimeType: canonicalMime, ext };
  }

  // OOXML (.docx, .xlsx, .pptx): must be a ZIP archive containing [Content_Types].xml and its target folder
  if (buffer.length < ZIP_MAGIC.length || !buffer.subarray(0, ZIP_MAGIC.length).equals(ZIP_MAGIC)) {
    return {
      valid: false,
      reason: `File signature check failed: ${ext} file must be a valid OOXML ZIP container.`,
    };
  }

  const requiredDir = OOXML_REQUIRED_MARKER[ext];
  if (!buffer.includes(Buffer.from("[Content_Types].xml")) || !buffer.includes(Buffer.from(requiredDir))) {
    return {
      valid: false,
      reason: `File structure check failed: ${ext} archive is missing required OOXML metadata.`,
    };
  }

  return { valid: true, mimeType: canonicalMime, ext };
}

// --- 7. OS-Level Sandbox Directory & Network Namespace Probe ---

export function createReadOnlySandboxDir(): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "dpl-sandbox-"));
  try {
    fs.chmodSync(dir, 0o555);
  } catch {
    // Non-POSIX filesystems ignore chmod
  }
  return dir;
}

export function probeUnshareNetworkIsolation(): boolean {
  if (process.platform !== "linux") return false;
  try {
    execFileSync("unshare", ["-rn", "/bin/true"], {
      stdio: "ignore",
      timeout: 1500,
    });
    return true;
  } catch {
    return false;
  }
}
