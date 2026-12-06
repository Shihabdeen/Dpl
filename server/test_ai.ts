/**
 * Automated tests for DPL Phase 3 Server AI Engine (`server/ai.ts` & `/api/ai/*`).
 * Run via: npm run test:ai
 */

import assert from "node:assert/strict";
import { AICapabilityService, GeminiAIProvider, MockAIProvider } from "./ai.ts";
import { GeminiQuotaGuard, SlidingWindowRateLimiter } from "./security.ts";

let passed = 0;
let failed = 0;

async function test(name: string, fn: () => void | Promise<void>) {
  try {
    await fn();
    passed += 1;
    console.log(`PASS  ${name}`);
  } catch (err) {
    failed += 1;
    console.error(`FAIL  ${name}`);
    console.error("     ", err instanceof Error ? err.message : String(err));
  }
}

function makeService(opts?: {
  configured?: boolean;
  enabled?: boolean;
  responder?: (req: { op: string; userPrompt: string }, signal: AbortSignal) => Promise<string>;
  maxPerMin?: number;
  maxDailyReq?: number;
  maxResponseChars?: number;
  maxPromptChars?: number;
  timeoutMs?: number;
}) {
  return new AICapabilityService({
    provider: new MockAIProvider({
      configured: opts?.configured ?? true,
      responder: opts?.responder,
    }),
    quota: new GeminiQuotaGuard(opts?.maxDailyReq ?? 100, 10_000_000),
    rateLimiter: new SlidingWindowRateLimiter(opts?.maxPerMin ?? 20, 60_000),
    enabled: opts?.enabled ?? true,
    maxResponseChars: opts?.maxResponseChars ?? 12_000,
    maxPromptChars: opts?.maxPromptChars ?? 8_000,
    timeoutMs: opts?.timeoutMs ?? 2_000,
  });
}

async function main() {
  // 1. Mock provider handles all 7 operations
  await test("MockAIProvider executes all 7 AI operations", async () => {
    const svc = makeService();
    const cases: Array<[string, string[]]> = [
      ["GENERATE", ["Explain compilers"]],
      ["ANALYZE", ["Quarterly revenue grew 12%."]],
      ["SUMMARIZE", ["Long article body..."]],
      ["TRANSLATE", ["Hello world", "Spanish"]],
      ["CLASSIFY", ["Server returned 500 error"]],
      ["CODE", ["Binary search in DPL"]],
      ["EXPLAIN", ["LET x = 1 + 2"]],
    ];
    for (const [op, args] of cases) {
      const res = await svc.invoke({ op, args, clientKey: "c1", route: "/test" });
      assert.equal(res.ok, true, `${op} failed: ${res.error}`);
      assert.equal(res.status, 200);
      assert.equal(res.op, op);
      assert.equal(res.provider, "mock");
      assert.ok(res.text?.includes(`[mock:${op}]`));
    }
  });

  // 2. Missing API key returns 503 MISSING_API_KEY (never fake text)
  await test("Missing API key returns structured 503 error", async () => {
    const svc = makeService({ configured: false });
    const res = await svc.invoke({
      op: "GENERATE",
      args: ["Hello"],
      clientKey: "c2",
      route: "/test",
    });
    assert.equal(res.ok, false);
    assert.equal(res.status, 503);
    assert.equal(res.code, "MISSING_API_KEY");
    assert.equal(res.text, undefined);

    // Also confirm GeminiAIProvider rejects placeholder key
    const gp = new GeminiAIProvider({ getApiKey: () => "MY_GEMINI_API_KEY" });
    assert.equal(gp.isConfigured(), false);
  });

  // 3. Disabled AI capability configuration
  await test("Disabled AI config returns 503 AI_DISABLED", async () => {
    const svc = makeService({ enabled: false });
    const res = await svc.invoke({
      op: "GENERATE",
      args: ["Hello"],
      clientKey: "c3",
      route: "/test",
    });
    assert.equal(res.ok, false);
    assert.equal(res.status, 503);
    assert.equal(res.code, "AI_DISABLED");
  });

  // 4. Invalid operation, arity, empty prompt, oversized prompt
  await test("Rejects invalid op, arity, empty prompt, non-string, and oversized prompt", async () => {
    const svc = makeService({ maxPromptChars: 20 });

    const r1 = await svc.invoke({ op: "SHELL", args: ["ls"], clientKey: "c4", route: "/test" });
    assert.equal(r1.status, 400);
    assert.equal(r1.code, "INVALID_OPERATION");

    const r2 = await svc.invoke({ op: "TRANSLATE", args: ["hi"], clientKey: "c4", route: "/test" });
    assert.equal(r2.status, 400);
    assert.equal(r2.code, "INVALID_ARITY");

    const r3 = await svc.invoke({ op: "GENERATE", args: ["   "], clientKey: "c4", route: "/test" });
    assert.equal(r3.status, 400);
    assert.equal(r3.code, "INVALID_PROMPT");

    const r4 = await svc.invoke({ op: "GENERATE", args: [123], clientKey: "c4", route: "/test" });
    assert.equal(r4.status, 400);
    assert.equal(r4.code, "INVALID_PROMPT");

    const r5 = await svc.invoke({
      op: "GENERATE",
      args: ["a".repeat(25)],
      clientKey: "c4",
      route: "/test",
    });
    assert.equal(r5.status, 400);
    assert.equal(r5.code, "PROMPT_TOO_LARGE");
  });

  // 5. Provider timeout returns 504 PROVIDER_TIMEOUT
  await test("Provider timeout aborts request and returns 504", async () => {
    let sawAbort = false;
    const svc = makeService({
      timeoutMs: 60,
      responder: (_req, signal) =>
        new Promise<string>((resolve) => {
          signal.addEventListener("abort", () => {
            sawAbort = true;
          });
          setTimeout(() => resolve("too late"), 500);
        }),
    });
    const res = await svc.invoke({
      op: "GENERATE",
      args: ["slow prompt"],
      clientKey: "c5",
      route: "/test",
    });
    assert.equal(res.ok, false);
    assert.equal(res.status, 504);
    assert.equal(res.code, "PROVIDER_TIMEOUT");
    assert.equal(sawAbort, true);
  });

  // 6. Provider failure maps error safely without leaking secrets
  await test("Provider failure hides raw stack/secrets", async () => {
    const fakeKey = "AIzaSySUPERSECRETKEY1234567890XYZ";
    const svc = makeService({
      responder: async () => {
        const err = new Error(`Upstream failed with key ${fakeKey}`);
        (err as { status?: number }).status = 500;
        throw err;
      },
    });
    const res = await svc.invoke({
      op: "ANALYZE",
      args: ["test"],
      clientKey: "c6",
      route: "/test",
    });
    assert.equal(res.ok, false);
    assert.equal(res.status, 502);
    assert.equal(res.code, "PROVIDER_ERROR");
    assert.ok(!res.error?.includes(fakeKey));
  });

  // 7. Rate limiting returns 429 with retryAfterSec
  await test("Rate limiting blocks bursts with 429 RATE_LIMITED", async () => {
    const svc = makeService({ maxPerMin: 2 });
    assert.equal((await svc.invoke({ op: "GENERATE", args: ["1"], clientKey: "burst", route: "/test" })).ok, true);
    assert.equal((await svc.invoke({ op: "GENERATE", args: ["2"], clientKey: "burst", route: "/test" })).ok, true);
    const blocked = await svc.invoke({ op: "GENERATE", args: ["3"], clientKey: "burst", route: "/test" });
    assert.equal(blocked.ok, false);
    assert.equal(blocked.status, 429);
    assert.equal(blocked.code, "RATE_LIMITED");
    assert.ok((blocked.retryAfterSec ?? 0) >= 1);
  });

  // 8. Daily quota / cost control guard
  await test("Daily quota guard blocks requests past daily limit", async () => {
    const svc = makeService({ maxDailyReq: 1 });
    assert.equal((await svc.invoke({ op: "GENERATE", args: ["1"], clientKey: "q1", route: "/test" })).ok, true);
    const blocked = await svc.invoke({ op: "GENERATE", args: ["2"], clientKey: "q2", route: "/test" });
    assert.equal(blocked.ok, false);
    assert.equal(blocked.status, 429);
    assert.equal(blocked.code, "QUOTA_EXCEEDED");
  });

  // 9. Maximum response size truncation
  await test("Maximum response size caps provider text cleanly", async () => {
    const svc = makeService({
      maxResponseChars: 40,
      responder: async () => "Z".repeat(200),
    });
    const res = await svc.invoke({ op: "CODE", args: ["hi"], clientKey: "m1", route: "/test" });
    assert.equal(res.ok, true);
    assert.equal(res.truncated, true);
    assert.equal(res.text?.length, 40);
  });

  // 10. Secret leakage redacted from provider text response
  await test("Secret tokens inside provider responses are redacted", async () => {
    const fakeKey = "AIzaSyLEAKEDINOUTPUT9876543210ABC";
    const svc = makeService({
      responder: async () => `Here is token ${fakeKey} ok`,
    });
    const res = await svc.invoke({ op: "EXPLAIN", args: ["x=1"], clientKey: "s1", route: "/test" });
    assert.equal(res.ok, true);
    assert.ok(!res.text?.includes(fakeKey));
    assert.ok(res.text?.includes("[REDACTED]"));
  });

  // 11. Live HTTP checks against running dev server (if listening on port 3000)
  const baseUrl = "http://127.0.0.1:3000";
  let serverUp = false;
  try {
    const probe = await fetch(`${baseUrl}/api/ai/status`);
    serverUp = probe.ok;
  } catch {
    serverUp = false;
  }

  if (serverUp) {
    await test("Live HTTP: GET /api/ai/status exposes capabilities without leaking API key", async () => {
      const res = await fetch(`${baseUrl}/api/ai/status`);
      assert.equal(res.status, 200);
      const raw = await res.text();
      assert.ok(!raw.includes("AIza"), "Status endpoint must never expose API key");
      const data = JSON.parse(raw) as { ok: boolean; operations: string[]; provider: string };
      assert.equal(data.ok, true);
      assert.equal(data.provider, "gemini");
      assert.equal(data.operations.length, 7);
    });

    await test("Live HTTP: POST /api/ai/invoke rejects invalid operation with 400", async () => {
      const res = await fetch(`${baseUrl}/api/ai/invoke`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ op: "INVALID_OP", args: ["hi"] }),
      });
      assert.equal(res.status, 400);
      const data = (await res.json()) as { ok: boolean; code: string };
      assert.equal(data.ok, false);
      assert.equal(data.code, "INVALID_OPERATION");
    });

    await test("Live HTTP: POST /api/ai/invoke rejects empty prompt with 400", async () => {
      const res = await fetch(`${baseUrl}/api/ai/invoke`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ op: "GENERATE", args: ["   "] }),
      });
      assert.equal(res.status, 400);
      const data = (await res.json()) as { ok: boolean; code: string };
      assert.equal(data.ok, false);
      assert.equal(data.code, "INVALID_PROMPT");
    });
  } else {
    console.log("INFO  Dev server not running on :3000 — skipped live HTTP AI checks.");
  }

  console.log(`\nServer AI test results: ${passed} passed, ${failed} failed.`);
  if (failed > 0) process.exit(1);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
