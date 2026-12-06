import assert from "node:assert/strict";
import {
  ConcurrencyLimiter,
  GeminiQuotaGuard,
  SlidingWindowRateLimiter,
  mapUpstreamGeminiError,
  sanitizeErrorMessage,
  validateDocumentUpload,
} from "./security.ts";

let passed = 0;
function test(name: string, fn: () => void | Promise<void>) {
  return Promise.resolve()
    .then(fn)
    .then(() => {
      passed += 1;
      console.log(`PASS  ${name}`);
    });
}

async function run() {
  // 1. Concurrency limiter overload
  await test("ConcurrencyLimiter enforces max concurrent slots", () => {
    const lim = new ConcurrencyLimiter(2);
    const r1 = lim.tryAcquire();
    const r2 = lim.tryAcquire();
    const r3 = lim.tryAcquire();
    assert.ok(r1 !== null);
    assert.ok(r2 !== null);
    assert.equal(r3, null, "3rd acquisition must be rejected when limit is 2");
    assert.equal(lim.current, 2);
    r1();
    r1(); // idempotent release
    assert.equal(lim.current, 1);
    const r4 = lim.tryAcquire();
    assert.ok(r4 !== null);
    r2();
    r4();
    assert.equal(lim.current, 0);
  });

  // 2. Rate limiter burst control
  await test("SlidingWindowRateLimiter blocks bursts and resets after window", () => {
    const rl = new SlidingWindowRateLimiter(3, 1000);
    assert.equal(rl.check("client-a", 1000).allowed, true);
    assert.equal(rl.check("client-a", 1100).allowed, true);
    assert.equal(rl.check("client-a", 1200).allowed, true);
    const blocked = rl.check("client-a", 1300);
    assert.equal(blocked.allowed, false);
    assert.ok(blocked.retryAfterSec >= 1);
    // Different client unaffected
    assert.equal(rl.check("client-b", 1300).allowed, true);
    // Window elapsed
    assert.equal(rl.check("client-a", 2100).allowed, true);
  });

  // 3. Gemini daily usage & cost quota guard
  await test("GeminiQuotaGuard enforces daily request and byte limits", () => {
    const q = new GeminiQuotaGuard(2, 1000);
    assert.equal(q.consume(400).allowed, true);
    assert.equal(q.consume(700).allowed, false); // exceeds 1000 bytes
    assert.equal(q.consume(400).allowed, true);
    assert.equal(q.consume(10).allowed, false); // exceeds 2 requests
  });

  // 4. Document MIME + magic-byte signature validation
  await test("validateDocumentUpload accepts valid PDF signature", () => {
    const pdf = Buffer.from("%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF");
    const res = validateDocumentUpload("spec.pdf", "application/pdf", pdf, 1024 * 1024);
    assert.equal(res.valid, true);
  });

  await test("validateDocumentUpload rejects plain text disguised as .pdf", () => {
    const fake = Buffer.from("Hello, I am not a real PDF file.");
    const res = validateDocumentUpload("fake.pdf", "application/pdf", fake, 1024 * 1024);
    assert.equal(res.valid, false);
  });

  await test("validateDocumentUpload rejects ELF/PE/shebang executables renamed to .pdf/.docx", () => {
    const elf = Buffer.from([0x7f, 0x45, 0x4c, 0x46, 0x02, 0x01]);
    const pe = Buffer.from([0x4d, 0x5a, 0x90, 0x00]);
    const sh = Buffer.from("#!/bin/sh\nrm -rf /\n");
    assert.equal(validateDocumentUpload("a.pdf", "application/pdf", elf, 1024).valid, false);
    assert.equal(
      validateDocumentUpload(
        "b.docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        pe,
        1024
      ).valid,
      false
    );
    assert.equal(
      validateDocumentUpload(
        "c.xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        sh,
        1024
      ).valid,
      false
    );
  });

  await test("validateDocumentUpload rejects plain ZIP or mismatched OOXML types", () => {
    const plainZip = Buffer.concat([Buffer.from([0x50, 0x4b, 0x03, 0x04]), Buffer.from("hello.txt")]);
    assert.equal(
      validateDocumentUpload(
        "notdoc.docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        plainZip,
        1024
      ).valid,
      false
    );

    const docxBuf = Buffer.concat([
      Buffer.from([0x50, 0x4b, 0x03, 0x04]),
      Buffer.from("[Content_Types].xml word/document.xml"),
    ]);
    assert.equal(
      validateDocumentUpload(
        "valid.docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        docxBuf,
        1024
      ).valid,
      true
    );
    // .docx renamed to .xlsx must be rejected
    assert.equal(
      validateDocumentUpload(
        "disguised.xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        docxBuf,
        1024
      ).valid,
      false
    );
  });

  await test("validateDocumentUpload rejects unsupported extension, empty, oversized, and wrong MIME", () => {
    const pdf = Buffer.from("%PDF-1.7\n");
    assert.equal(validateDocumentUpload("script.js", "text/javascript", pdf, 1024).valid, false);
    assert.equal(validateDocumentUpload("empty.pdf", "application/pdf", Buffer.alloc(0), 1024).valid, false);
    assert.equal(validateDocumentUpload("big.pdf", "application/pdf", Buffer.concat([pdf, Buffer.alloc(2000)]), 1024).valid, false);
    assert.equal(validateDocumentUpload("badmime.pdf", "text/html", pdf, 1024).valid, false);
  });

  // 5. Secret redaction & upstream error mapping
  await test("sanitizeErrorMessage redacts API keys and tokens", () => {
    const sample = "Error calling API with key AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz1234 and Bearer eyJhbGciOiJIUzI1NiJ9.abc";
    const cleaned = sanitizeErrorMessage(sample);
    assert.ok(!cleaned.includes("AIzaSy"));
    assert.ok(!cleaned.includes("eyJhbGci"));
    assert.ok(cleaned.includes("[REDACTED]"));
  });

  await test("mapUpstreamGeminiError hides raw details across status codes", () => {
    const e403 = mapUpstreamGeminiError(new Error("PERMISSION_DENIED: AIzaSySECRETKEY1234567890123"));
    assert.equal(e403.status, 503);
    assert.ok(!e403.message.includes("AIzaSy"));

    const e429 = mapUpstreamGeminiError(new Error("429 RESOURCE_EXHAUSTED"));
    assert.equal(e429.status, 429);

    const e500 = mapUpstreamGeminiError(new Error("internal stack trace secret=topsecret"));
    assert.equal(e500.status, 502);
    assert.ok(!e500.message.includes("topsecret"));
  });

  // 6. Live HTTP server checks (when server is running on port 3000)
  const baseUrl = "http://127.0.0.1:3000";
  const healthRes = await fetch(`${baseUrl}/api/health`);
  assert.equal(healthRes.status, 200);
  assert.equal(healthRes.headers.get("x-content-type-options"), "nosniff");
  assert.equal(healthRes.headers.get("x-powered-by"), null);

  await test("Live HTTP: oversized JSON body returns 413", async () => {
    const res = await fetch(`${baseUrl}/api/execute`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: "A".repeat(150_000) }),
    });
    assert.equal(res.status, 413);
  });

  await test("Live HTTP: spoofed .pdf upload rejected with 400", async () => {
    const form = new FormData();
    form.append("file", new Blob(["NOT A REAL PDF"], { type: "application/pdf" }), "spoof.pdf");
    form.append("mode", "summarize");
    const res = await fetch(`${baseUrl}/api/docs/analyze`, {
      method: "POST",
      body: form,
    });
    assert.equal(res.status, 400);
    const data = (await res.json()) as { ok: boolean; error: string };
    assert.equal(data.ok, false);
    assert.match(data.error, /signature/i);
  });

  await test("Live HTTP: concurrent execution overload triggers 503", async () => {
    const busyProgram =
      'DOLPHIN 1.0\nAPP "Busy"\nSTART {\n  LET s = 0\n  REPEAT 4000 TIMES {\n    s = s + 1\n  }\n  PRINT s\n}';
    const calls = Array.from({ length: 12 }, () =>
      fetch(`${baseUrl}/api/execute`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: busyProgram, includeArtifacts: false }),
      }).then((r) => r.status)
    );
    const statuses = await Promise.all(calls);
    assert.ok(statuses.includes(200), `Expected some 200s, got ${statuses.join(",")}`);
    assert.ok(statuses.includes(503), `Expected 503 overload rejections, got ${statuses.join(",")}`);
  });

  console.log(`\nAll ${passed} server security tests passed.`);
}

run().catch((err) => {
  console.error("SECURITY TEST FAILED:", err);
  process.exit(1);
});
