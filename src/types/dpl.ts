export type DiagnosticStage = "lexer" | "parser" | "semantic" | "runtime" | "compiler";

export interface DPLDiagnostic {
  stage: DiagnosticStage;
  severity: "error" | "warning";
  message: string;
  line: number;
  column: number;
  hint?: string;
}

export interface DPLToken {
  type: string;
  value: unknown;
  lexeme: string;
  line: number;
  column: number;
}

export interface DPLSymbol {
  name: string;
  kind: "variable" | "function" | "parameter";
  scope: string;
  line: number;
  arity: number | null;
  used: boolean;
}

export interface DPLIRInstruction {
  index: number;
  op: string;
  target: string | null;
  args: unknown[];
  line: number;
  text: string;
}

export interface DPLVariable {
  name: string;
  type: string;
  value: string;
}

export type ExecutionMode = "ast" | "vm";

export interface ExecutionResult {
  ok: boolean;
  engine?: string;
  mode?: ExecutionMode;
  durationMs: number;
  output: string[];
  errors: DPLDiagnostic[];
  warnings: DPLDiagnostic[];
  variables: DPLVariable[];
  steps: number;
  appName: string | null;
  version: string | null;
  artifacts: {
    tokens: DPLToken[];
    ast: Record<string, unknown> | null;
    symbols: DPLSymbol[];
    ir: DPLIRInstruction[];
  };
}

export interface TestRecord {
  name: string;
  suite: string;
  status: "passed" | "failed" | "error";
  durationMs: number;
  detail: string | null;
}

export interface TestSuiteResult {
  ok: boolean;
  total: number;
  passed: number;
  failed: number;
  durationMs: number;
  tests: TestRecord[];
  error?: string;
}

export interface SavedProject {
  id: string;
  name: string;
  code: string;
  inputs: string;
  updatedAt: string;
}

export interface ExampleProgram {
  id: string;
  name: string;
  summary: string;
  code: string;
  defaultInputs?: string;
}

export type DocAnalyzeMode = "summarize" | "extract" | "qa" | "dpl";

export interface StructuredExtraction {
  title?: string;
  documentType?: string;
  summary?: string;
  keyPoints?: string[];
  records?: Array<{
    field: string;
    value: string;
    context?: string;
  }>;
}

export interface DocAnalyzeResponse {
  ok: boolean;
  mode?: DocAnalyzeMode;
  fileName?: string;
  mimeType?: string;
  sizeBytes?: number;
  text?: string;
  dplCode?: string;
  structured?: StructuredExtraction;
  error?: string;
}

export interface BootstrapCorpusRow {
  name: string;
  expectOk: boolean;
  passed: boolean;
  equivalent: boolean;
  irCount: number;
  irHashA: string;
  irHashB: string;
  stageFailedA: string | null;
  stageFailedB: string | null;
  stepsB: number;
  durationMsA: number;
  durationMsB: number;
  firstDiff: unknown;
}

export interface BootstrapModuleRow {
  module: string;
  lines: number;
  tokens: number;
  irCount: number;
  stage0Hash: string;
  stage1Hash: string;
  stage2Hash: string;
  stage0Ms: number;
  stage1Ms: number;
  stage2Ms: number;
  steps: number;
  matchAB: boolean;
  deterministic: boolean;
  fixpoint: boolean;
  firstDiff: unknown;
}

export interface BootstrapReport {
  ok: boolean;
  bootstrapStage: number;
  referenceCompiler: string;
  selfHostCompiler: string;
  totalSelfHostLines: number;
  totalSelfHostIR: number;
  corpusPassed: number;
  corpusTotal: number;
  modulesFixpoint: number;
  modulesTotal: number;
  durationMs: number;
  corpus: BootstrapCorpusRow[];
  modules: BootstrapModuleRow[];
  error?: string;
}

export interface SelfHostModuleFile {
  name: string;
  lines: number;
  bytes: number;
  code: string;
}

export interface CompareReport {
  ok: boolean;
  equivalent?: boolean;
  compilerA?: {
    ok: boolean;
    compiler: string;
    irCount: number;
    irHash: string;
    tokenCount: number;
    durationMs: number;
    stageFailed: string | null;
    errors: DPLDiagnostic[];
  };
  compilerB?: {
    ok: boolean;
    compiler: string;
    irCount: number;
    irHash: string;
    tokenCount: number;
    steps: number;
    durationMs: number;
    stageFailed: string | null;
    errors: DPLDiagnostic[];
  };
  firstDiff?: unknown;
  error?: string;
}

export interface WebBuildFile {
  path: string;
  content: string;
  bytes: number;
}

export interface WebCompileResult {
  ok: boolean;
  target?: string;
  compilerVersion?: string;
  appName?: string | null;
  version?: string | null;
  sourceFile?: string;
  includeSourceMap?: boolean;
  irCount?: number;
  files?: WebBuildFile[];
  totalBytes?: number;
  warnings?: DPLDiagnostic[];
  errors: DPLDiagnostic[];
  supportedModules?: string[];
  unsupportedServerModules?: string[];
}

export type AndroidPermissionKey = "internet" | "camera" | "location" | "bluetooth";

export interface AndroidCompileResult {
  ok: boolean;
  target?: string;
  compilerVersion?: string;
  apkGenerated?: boolean;
  appName?: string | null;
  packageId?: string | null;
  version?: string | null;
  sourceFile?: string;
  permissions?: AndroidPermissionKey[];
  includeFirebase?: boolean;
  irCount?: number;
  files?: WebBuildFile[];
  totalBytes?: number;
  warnings?: DPLDiagnostic[];
  errors: DPLDiagnostic[];
  allowedPermissions?: AndroidPermissionKey[];
  supportedModules?: string[];
}

