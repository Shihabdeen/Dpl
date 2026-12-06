/**
 * Modular server-side AI Engine for Dolphin Language (DPL) Phase 3.
 *
 * Architecture:
 *   DPL Program -> AI Stdlib -> Restricted Capability API -> AIProviderAdapter -> Gemini API
 *
 * Security invariants:
 * - API keys remain strictly server-side (`process.env.GEMINI_API_KEY`).
 * - Never returns simulated AI responses in production.
 * - Strictly validates operation name, argument arity, types, and lengths.
 * - Enforces rate limits, daily usage/cost quotas, output token caps, response size caps,
 *   and request timeouts.
 * - Redacts secrets from all errors and responses; never logs prompts or credentials.
 */

import { GoogleGenAI } from "@google/genai";
import {
  GeminiQuotaGuard,
  SlidingWindowRateLimiter,
  logSecurityEvent,
  mapUpstreamGeminiError,
  sanitizeErrorMessage,
} from "./security.ts";

export type AIOperation =
  | "GENERATE"
  | "ANALYZE"
  | "SUMMARIZE"
  | "TRANSLATE"
  | "CLASSIFY"
  | "CODE"
  | "EXPLAIN";

export const VALID_AI_OPERATIONS: ReadonlySet<AIOperation> = new Set<AIOperation>([
  "GENERATE",
  "ANALYZE",
  "SUMMARIZE",
  "TRANSLATE",
  "CLASSIFY",
  "CODE",
  "EXPLAIN",
]);

export const DEFAULT_AI_MODEL = "gemini-4-hydrogen";
export const DEFAULT_AI_MAX_PROMPT_CHARS = 8_000;
export const DEFAULT_AI_MAX_LANGUAGE_CHARS = 64;
export const DEFAULT_AI_MAX_RESPONSE_CHARS = 12_000;
export const DEFAULT_AI_MAX_OUTPUT_TOKENS = 1_024;
export const DEFAULT_AI_TIMEOUT_MS = 15_000;

export interface AIProviderRequest {
  op: AIOperation;
  systemInstruction: string;
  userPrompt: string;
  maxOutputTokens: number;
}

export interface AIProviderResponse {
  text: string;
  model?: string;
}

/**
 * Pluggable AI provider interface allowing future providers (OpenAI, Anthropic, local models)
 * without changing DPL syntax or the capability service.
 */
export interface AIProviderAdapter {
  readonly name: string;
  readonly model: string;
  isConfigured(): boolean;
  invoke(request: AIProviderRequest, signal: AbortSignal): Promise<AIProviderResponse>;
}

export interface AICapabilityResult {
  ok: boolean;
  status: number;
  op?: AIOperation;
  provider?: string;
  model?: string;
  text?: string;
  truncated?: boolean;
  code?: string;
  error?: string;
  retryAfterSec?: number;
}

export function buildAIPrompt(op: AIOperation, args: string[]): {
  systemInstruction: string;
  userPrompt: string;
} {
  switch (op) {
    case "GENERATE":
      return {
        systemInstruction:
          "You are the Dolphin Language (DPL) AI standard library engine. Respond clearly, accurately, and concisely in plain text.",
        userPrompt: args[0],
      };
    case "ANALYZE":
      return {
        systemInstruction:
          "Analyze the provided text. Identify key themes, structure, notable facts, tone, and potential issues in a concise plain-text summary.",
        userPrompt: `Analyze the following text:\n\n${args[0]}`,
      };
    case "SUMMARIZE":
      return {
        systemInstruction:
          "Produce a concise, faithful summary of the provided text without inventing facts.",
        userPrompt: `Summarize the following text:\n\n${args[0]}`,
      };
    case "TRANSLATE":
      return {
        systemInstruction:
          "Translate the provided text accurately into the requested target language. Output only the translation.",
        userPrompt: `Target language: ${args[1]}\n\nText to translate:\n${args[0]}`,
      };
    case "CLASSIFY":
      return {
        systemInstruction:
          "Classify the provided text into a clear primary category, sentiment/intent if applicable, and a one-sentence rationale.",
        userPrompt: `Classify the following text:\n\n${args[0]}`,
      };
    case "CODE":
      return {
        systemInstruction:
          "Write clean, correct, well-structured code for the requested programming task with minimal commentary.",
        userPrompt: args[0],
      };
    case "EXPLAIN":
      return {
        systemInstruction:
          "Explain clearly and concisely what the provided source code does, including key logic, inputs, outputs, and any edge cases.",
        userPrompt: `Explain the following code:\n\n${args[0]}`,
      };
  }
}

/**
 * Production Gemini adapter backed by `@google/genai`.
 * Reads `GEMINI_API_KEY` strictly on the server via the supplied getter.
 */
export class GeminiAIProvider implements AIProviderAdapter {
  readonly name = "gemini";
  readonly model: string;
  private readonly getApiKey: () => string | undefined;

  constructor(opts?: { model?: string; getApiKey?: () => string | undefined }) {
    this.model = opts?.model?.trim() || process.env.DPL_AI_MODEL?.trim() || DEFAULT_AI_MODEL;
    this.getApiKey = opts?.getApiKey ?? (() => process.env.GEMINI_API_KEY);
  }

  private resolveKey(): string | null {
    const key = this.getApiKey();
    if (!key) return null;
    const trimmed = key.trim();
    if (!trimmed || trimmed === "MY_GEMINI_API_KEY") return null;
    return trimmed;
  }

  isConfigured(): boolean {
    return this.resolveKey() !== null;
  }

  async invoke(request: AIProviderRequest, signal: AbortSignal): Promise<AIProviderResponse> {
    const apiKey = this.resolveKey();
    if (!apiKey) {
      const err = new Error("Missing server API key.");
      (err as { code?: string }).code = "MISSING_API_KEY";
      throw err;
    }
    if (signal.aborted) {
      const err = new Error("AI request timed out.");
      err.name = "AbortError";
      throw err;
    }

    const ai = new GoogleGenAI({ apiKey });
    const response = await ai.models.generateContent({
      model: this.model,
      contents: request.userPrompt,
      config: {
        systemInstruction: request.systemInstruction,
        maxOutputTokens: request.maxOutputTokens,
        abortSignal: signal,
      },
    });

    return {
      text: response.text ?? "",
      model: this.model,
    };
  }
}

/**
 * Deterministic mock adapter exported strictly for automated tests.
 * Never wired into production routes.
 */
export class MockAIProvider implements AIProviderAdapter {
  readonly name = "mock";
  readonly model = "mock-test-1";
  private readonly configured: boolean;
  private readonly responder: (req: AIProviderRequest, signal: AbortSignal) => Promise<string>;

  constructor(opts?: {
    configured?: boolean;
    responder?: (req: AIProviderRequest, signal: AbortSignal) => Promise<string>;
  }) {
    this.configured = opts?.configured ?? true;
    this.responder =
      opts?.responder ??
      (async (req) => `[mock:${req.op}] ${req.userPrompt.slice(0, 120)}`);
  }

  isConfigured(): boolean {
    return this.configured;
  }

  async invoke(request: AIProviderRequest, signal: AbortSignal): Promise<AIProviderResponse> {
    const text = await this.responder(request, signal);
    return { text, model: this.model };
  }
}

export interface AICapabilityServiceOptions {
  provider: AIProviderAdapter;
  quota: GeminiQuotaGuard;
  rateLimiter: SlidingWindowRateLimiter;
  enabled?: boolean;
  maxPromptChars?: number;
  maxLanguageChars?: number;
  maxResponseChars?: number;
  maxOutputTokens?: number;
  timeoutMs?: number;
}

export class AICapabilityService {
  private readonly provider: AIProviderAdapter;
  private readonly quota: GeminiQuotaGuard;
  private readonly rateLimiter: SlidingWindowRateLimiter;
  private readonly enabled: boolean;
  private readonly maxPromptChars: number;
  private readonly maxLanguageChars: number;
  private readonly maxResponseChars: number;
  private readonly maxOutputTokens: number;
  private readonly timeoutMs: number;

  constructor(opts: AICapabilityServiceOptions) {
    this.provider = opts.provider;
    this.quota = opts.quota;
    this.rateLimiter = opts.rateLimiter;
    this.enabled = opts.enabled ?? process.env.DPL_AI_ENABLED !== "false";
    this.maxPromptChars = opts.maxPromptChars ?? DEFAULT_AI_MAX_PROMPT_CHARS;
    this.maxLanguageChars = opts.maxLanguageChars ?? DEFAULT_AI_MAX_LANGUAGE_CHARS;
    this.maxResponseChars = opts.maxResponseChars ?? DEFAULT_AI_MAX_RESPONSE_CHARS;
    this.maxOutputTokens = opts.maxOutputTokens ?? DEFAULT_AI_MAX_OUTPUT_TOKENS;
    this.timeoutMs = opts.timeoutMs ?? DEFAULT_AI_TIMEOUT_MS;
  }

  getStatus() {
    return {
      enabled: this.enabled,
      configured: this.provider.isConfigured(),
      provider: this.provider.name,
      model: this.provider.model,
      operations: Array.from(VALID_AI_OPERATIONS),
      limits: {
        maxPromptChars: this.maxPromptChars,
        maxResponseChars: this.maxResponseChars,
        maxOutputTokens: this.maxOutputTokens,
        timeoutMs: this.timeoutMs,
      },
      quota: this.quota.snapshot(),
    };
  }

  async invoke(params: {
    op: unknown;
    args: unknown;
    clientKey: string;
    route: string;
  }): Promise<AICapabilityResult> {
    const { op, args, clientKey, route } = params;

    if (!this.enabled) {
      return {
        ok: false,
        status: 503,
        code: "AI_DISABLED",
        error: "AI capabilities are disabled by server configuration (DPL_AI_ENABLED=false).",
      };
    }

    // 1. Validate operation name
    if (typeof op !== "string" || !VALID_AI_OPERATIONS.has(op as AIOperation)) {
      return {
        ok: false,
        status: 400,
        code: "INVALID_OPERATION",
        error:
          "Unsupported AI operation. Allowed: GENERATE, ANALYZE, SUMMARIZE, TRANSLATE, CLASSIFY, CODE, EXPLAIN.",
      };
    }
    const validOp = op as AIOperation;

    // 2. Validate arguments & sizes
    if (!Array.isArray(args)) {
      return {
        ok: false,
        status: 400,
        code: "INVALID_ARGUMENTS",
        error: "AI request 'args' must be an array of strings.",
      };
    }
    const expectedArity = validOp === "TRANSLATE" ? 2 : 1;
    if (args.length !== expectedArity) {
      return {
        ok: false,
        status: 400,
        code: "INVALID_ARITY",
        error: `AI.${validOp}() expects ${expectedArity} argument(s), got ${args.length}.`,
      };
    }

    const cleanArgs: string[] = [];
    for (let i = 0; i < args.length; i++) {
      const raw = args[i];
      if (typeof raw !== "string") {
        return {
          ok: false,
          status: 400,
          code: "INVALID_PROMPT",
          error: `AI.${validOp}() argument ${i + 1} must be a string.`,
        };
      }
      const trimmed = raw.trim();
      if (!trimmed) {
        return {
          ok: false,
          status: 400,
          code: "INVALID_PROMPT",
          error: `AI.${validOp}() argument ${i + 1} cannot be empty.`,
        };
      }
      if (validOp === "TRANSLATE" && i === 1) {
        if (trimmed.length > this.maxLanguageChars) {
          return {
            ok: false,
            status: 400,
            code: "INVALID_PROMPT",
            error: `Target language exceeds maximum length of ${this.maxLanguageChars} characters.`,
          };
        }
      } else if (raw.length > this.maxPromptChars) {
        return {
          ok: false,
          status: 400,
          code: "PROMPT_TOO_LARGE",
          error: `AI.${validOp}() prompt exceeds maximum length of ${this.maxPromptChars} characters.`,
        };
      }
      cleanArgs.push(trimmed);
    }

    // 3. Per-client rate limit
    const rate = this.rateLimiter.check(clientKey);
    if (!rate.allowed) {
      logSecurityEvent("ai_rate_limit_exceeded", "warn", route, {
        meta: { op: validOp, retryAfterSec: rate.retryAfterSec },
      });
      return {
        ok: false,
        status: 429,
        code: "RATE_LIMITED",
        retryAfterSec: rate.retryAfterSec,
        error: `AI rate limit exceeded. Retry in ${rate.retryAfterSec}s.`,
      };
    }

    // 4. Verify API key / provider configuration (no fake responses in production!)
    if (!this.provider.isConfigured()) {
      logSecurityEvent("ai_missing_api_key", "warn", route, {
        meta: { op: validOp, provider: this.provider.name },
      });
      return {
        ok: false,
        status: 503,
        code: "MISSING_API_KEY",
        error:
          "AI provider API key is not configured on the server. Set GEMINI_API_KEY in Settings > Secrets to enable IMPORT AI.",
      };
    }

    // 5. Daily usage & cost protection
    const promptBytes = Buffer.byteLength(cleanArgs.join("\n"), "utf-8");
    const quotaCheck = this.quota.consume(promptBytes);
    if (!quotaCheck.allowed) {
      logSecurityEvent("ai_quota_exceeded", "warn", route, {
        reason: quotaCheck.reason,
        meta: { op: validOp },
      });
      return {
        ok: false,
        status: 429,
        code: "QUOTA_EXCEEDED",
        error: quotaCheck.reason || "Daily AI usage quota exceeded.",
      };
    }

    const { systemInstruction, userPrompt } = buildAIPrompt(validOp, cleanArgs);
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const started = Date.now();

    try {
      const timeoutPromise = new Promise<never>((_resolve, reject) => {
        timer = setTimeout(() => {
          controller.abort();
          const err = new Error("AI request timed out.");
          err.name = "TimeoutError";
          reject(err);
        }, this.timeoutMs);
      });

      const response = await Promise.race([
        this.provider.invoke(
          {
            op: validOp,
            systemInstruction,
            userPrompt,
            maxOutputTokens: this.maxOutputTokens,
          },
          controller.signal
        ),
        timeoutPromise,
      ]);

      const rawText = typeof response.text === "string" ? response.text : "";
      const redacted = sanitizeErrorMessage(rawText);
      const truncated = redacted.length > this.maxResponseChars;
      const finalText = truncated ? redacted.slice(0, this.maxResponseChars) : redacted;

      logSecurityEvent("ai_capability_invoked", "info", route, {
        meta: {
          op: validOp,
          provider: this.provider.name,
          promptBytes,
          responseChars: finalText.length,
          truncated,
          durationMs: Date.now() - started,
        },
      });

      return {
        ok: true,
        status: 200,
        op: validOp,
        provider: this.provider.name,
        model: response.model ?? this.provider.model,
        text: finalText,
        truncated,
      };
    } catch (err) {
      const errName = err instanceof Error ? err.name : "";
      const isTimeout = errName === "TimeoutError" || errName === "AbortError" || controller.signal.aborted;
      if (isTimeout) {
        logSecurityEvent("ai_provider_timeout", "warn", route, {
          meta: { op: validOp, timeoutMs: this.timeoutMs },
        });
        return {
          ok: false,
          status: 504,
          code: "PROVIDER_TIMEOUT",
          error: `AI.${validOp}() timed out after ${Math.round(this.timeoutMs / 1000)}s.`,
        };
      }

      const mapped = mapUpstreamGeminiError(err);
      logSecurityEvent("ai_provider_error", "error", route, {
        meta: { op: validOp, status: mapped.status, provider: this.provider.name },
      });
      return {
        ok: false,
        status: mapped.status,
        code: "PROVIDER_ERROR",
        error: mapped.message,
      };
    } finally {
      if (timer !== undefined) clearTimeout(timer);
    }
  }
}
