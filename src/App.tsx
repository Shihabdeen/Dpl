import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Download,
  FileCode2,
  FolderPlus,
  Globe,
  Play,
  RotateCw,
  Save,
  Smartphone,
  Trash2,
  Upload,
} from "lucide-react";
import { AnalyzeView } from "./components/AnalyzeView";
import { AndroidExportModal } from "./components/AndroidExportModal";
import { BootstrapView } from "./components/BootstrapView";
import { DocsView } from "./components/DocsView";
import { DplCodeEditor } from "./components/DplCodeEditor";
import { InspectorView } from "./components/InspectorView";
import { TestsView } from "./components/TestsView";
import { WebExportModal } from "./components/WebExportModal";
import { EXAMPLE_PROGRAMS } from "./data/examples";
import type {
  BootstrapReport,
  ExecutionMode,
  ExecutionResult,
  SavedProject,
  TestSuiteResult,
} from "./types/dpl";

type ActiveView = "editor" | "inspector" | "bootstrap" | "tests" | "docs" | "analyze";
type TerminalTab = "output" | "errors" | "variables";

const STORAGE_KEY = "dolphin_ide_projects_v1";

function loadSavedProjects(): SavedProject[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export default function App() {
  const [activeView, setActiveView] = useState<ActiveView>("editor");
  const [projects, setProjects] = useState<SavedProject[]>(() => loadSavedProjects());
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null);
  const [fileName, setFileName] = useState<string>(EXAMPLE_PROGRAMS[0].name);
  const [code, setCode] = useState<string>(EXAMPLE_PROGRAMS[0].code);
  const [stdinText, setStdinText] = useState<string>(EXAMPLE_PROGRAMS[0].defaultInputs ?? "");
  const [isDirty, setIsDirty] = useState<boolean>(false);
  const [saveFeedback, setSaveFeedback] = useState<string | null>(null);

  const [cursor, setCursor] = useState<{ line: number; col: number }>({ line: 1, col: 1 });
  const [terminalTab, setTerminalTab] = useState<TerminalTab>("output");
  const [executionMode, setExecutionMode] = useState<ExecutionMode>("ast");
  const [isRunning, setIsRunning] = useState<boolean>(false);
  const [result, setResult] = useState<ExecutionResult | null>(null);

  const [isRunningTests, setIsRunningTests] = useState<boolean>(false);
  const [testSuite, setTestSuite] = useState<TestSuiteResult | null>(null);

  const [isVerifyingBootstrap, setIsVerifyingBootstrap] = useState<boolean>(false);
  const [bootstrapReport, setBootstrapReport] = useState<BootstrapReport | null>(null);
  const [webExportOpen, setWebExportOpen] = useState<boolean>(false);
  const [androidExportOpen, setAndroidExportOpen] = useState<boolean>(false);

  const importInputRef = useRef<HTMLInputElement | null>(null);

  const persistProjects = (next: SavedProject[]) => {
    setProjects(next);
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    } catch {
      // Ignore storage quota errors
    }
  };

  const usesInput = useMemo(() => /\bINPUT\b/.test(code), [code]);

  const errorLines = useMemo(() => {
    const set = new Set<number>();
    result?.errors.forEach((e) => set.add(e.line));
    return set;
  }, [result]);

  const warningLines = useMemo(() => {
    const set = new Set<number>();
    result?.warnings.forEach((w) => set.add(w.line));
    return set;
  }, [result]);

  const executeCode = useCallback(
    async (sourceOverride?: string, inputsOverride?: string, modeOverride?: ExecutionMode) => {
      const targetCode = sourceOverride ?? code;
      const targetInputsRaw = inputsOverride ?? stdinText;
      const targetMode = modeOverride ?? executionMode;
      const inputLines = targetInputsRaw.length > 0 ? targetInputsRaw.split(/\r?\n/) : [];

      setIsRunning(true);
      try {
        const res = await fetch("/api/execute", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            code: targetCode,
            inputs: inputLines,
            includeArtifacts: true,
            mode: targetMode,
          }),
        });
        const data = (await res.json()) as ExecutionResult;
        setResult(data);
        if (!data.ok && data.errors && data.errors.length > 0) {
          setTerminalTab("errors");
        } else {
          setTerminalTab("output");
        }
      } catch (err) {
        const message = err instanceof Error ? err.message : "Failed to reach execution server.";
        setResult({
          ok: false,
          durationMs: 0,
          output: [],
          warnings: [],
          variables: [],
          steps: 0,
          appName: null,
          version: null,
          artifacts: { tokens: [], ast: null, symbols: [], ir: [] },
          errors: [
            {
              stage: "compiler",
              severity: "error",
              message,
              line: 1,
              column: 1,
            },
          ],
        });
        setTerminalTab("errors");
      } finally {
        setIsRunning(false);
      }
    },
    [code, executionMode, stdinText]
  );

  // Run the default FirstProgram once on mount so the terminal shows real interpreter output
  useEffect(() => {
    void executeCode(EXAMPLE_PROGRAMS[0].code, "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const runTestSuite = useCallback(async () => {
    setIsRunningTests(true);
    try {
      const res = await fetch("/api/tests/run", { method: "POST" });
      const data = (await res.json()) as TestSuiteResult;
      setTestSuite(data);
    } catch (err) {
      setTestSuite({
        ok: false,
        total: 0,
        passed: 0,
        failed: 0,
        durationMs: 0,
        tests: [],
        error: err instanceof Error ? err.message : "Unable to contact test runner endpoint.",
      });
    } finally {
      setIsRunningTests(false);
    }
  }, []);

  const runBootstrapVerification = useCallback(async () => {
    setIsVerifyingBootstrap(true);
    try {
      const res = await fetch("/api/bootstrap/verify", { method: "POST" });
      const data = (await res.json()) as BootstrapReport;
      setBootstrapReport(data);
    } catch (err) {
      setBootstrapReport({
        ok: false,
        bootstrapStage: 3,
        referenceCompiler: "python-ref-0.1.0",
        selfHostCompiler: "dpl-selfhost-0.1.0",
        totalSelfHostLines: 0,
        totalSelfHostIR: 0,
        corpusPassed: 0,
        corpusTotal: 0,
        modulesFixpoint: 0,
        modulesTotal: 0,
        durationMs: 0,
        corpus: [],
        modules: [],
        error: err instanceof Error ? err.message : "Unable to run bootstrap verification.",
      });
    } finally {
      setIsVerifyingBootstrap(false);
    }
  }, []);

  const handleSaveProject = useCallback(() => {
    const cleanName = (fileName.trim() || "Untitled.dpl").endsWith(".dpl")
      ? fileName.trim() || "Untitled.dpl"
      : `${fileName.trim()}.dpl`;
    setFileName(cleanName);
    const now = new Date().toISOString();

    if (activeProjectId) {
      const next = projects.map((p) =>
        p.id === activeProjectId
          ? { ...p, name: cleanName, code, inputs: stdinText, updatedAt: now }
          : p
      );
      persistProjects(next);
    } else {
      const newProj: SavedProject = {
        id: `dpl-${Date.now()}`,
        name: cleanName,
        code,
        inputs: stdinText,
        updatedAt: now,
      };
      persistProjects([newProj, ...projects]);
      setActiveProjectId(newProj.id);
    }
    setIsDirty(false);
    setSaveFeedback("Saved");
    setTimeout(() => setSaveFeedback(null), 1500);
  }, [activeProjectId, code, fileName, projects, stdinText]);

  const handleNewProject = () => {
    setActiveProjectId(null);
    setFileName("NewProgram.dpl");
    const template = `DOLPHIN 1.0\n\nAPP "NewProgram"\n\nSTART {\n  LET message = "Hello from Dolphin"\n  PRINT message\n}`;
    setCode(template);
    setStdinText("");
    setIsDirty(true);
    setResult(null);
    setActiveView("editor");
  };

  const handleLoadExample = (exId: string) => {
    const ex = EXAMPLE_PROGRAMS.find((e) => e.id === exId);
    if (!ex) return;
    setActiveProjectId(null);
    setFileName(ex.name);
    setCode(ex.code);
    setStdinText(ex.defaultInputs ?? "");
    setIsDirty(false);
    setActiveView("editor");
    void executeCode(ex.code, ex.defaultInputs ?? "");
  };

  const handleLoadSaved = (proj: SavedProject) => {
    setActiveProjectId(proj.id);
    setFileName(proj.name);
    setCode(proj.code);
    setStdinText(proj.inputs);
    setIsDirty(false);
    setActiveView("editor");
    void executeCode(proj.code, proj.inputs);
  };

  const handleDeleteSaved = (id: string, e: React.MouseEvent) => {
    e.stopPropagation();
    const next = projects.filter((p) => p.id !== id);
    persistProjects(next);
    if (activeProjectId === id) {
      setActiveProjectId(null);
    }
  };

  const handleExportDpl = () => {
    const blob = new Blob([code], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = fileName.endsWith(".dpl") ? fileName : `${fileName}.dpl`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleImportDpl = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      const text = typeof reader.result === "string" ? reader.result : "";
      setActiveProjectId(null);
      setFileName(file.name);
      setCode(text);
      setStdinText("");
      setIsDirty(true);
      setActiveView("editor");
    };
    reader.readAsText(file);
    e.target.value = "";
  };

  const handleOpenSnippet = (name: string, snippet: string) => {
    setActiveProjectId(null);
    setFileName(name);
    setCode(snippet);
    setStdinText("");
    setIsDirty(true);
    setActiveView("editor");
    void executeCode(snippet, "");
  };

  const navItems: Array<{ id: ActiveView; label: string }> = [
    { id: "editor", label: "Editor" },
    { id: "inspector", label: "Inspector" },
    { id: "bootstrap", label: "Bootstrap" },
    { id: "tests", label: "Tests" },
    { id: "docs", label: "Docs" },
    { id: "analyze", label: "Analyze" },
  ];

  const errorCount = result?.errors.length ?? 0;
  const warnCount = result?.warnings.length ?? 0;

  return (
    <div className="flex h-screen w-full flex-col overflow-hidden bg-[#0B0E14] text-[#E6EDF3]">
      {/* Strict 3-zone Top Bar Contract */}
      <header className="flex h-13 shrink-0 items-center justify-between gap-8 border-b border-[#1F2735] bg-[#111620] px-5">
        {/* Zone 1: Single text element wordmark */}
        <button
          onClick={() => setActiveView("editor")}
          className="text-[15px] font-semibold tracking-tight text-[#E6EDF3] hover:text-white transition-colors whitespace-nowrap shrink-0 cursor-pointer"
        >
          Dolphin IDE
        </button>

        {/* Zone 2: 5 concise single-line text navigation links */}
        <nav className="flex items-center gap-6 overflow-x-auto text-sm font-medium">
          {navItems.map((item) => {
            const active = activeView === item.id;
            return (
              <button
                key={item.id}
                onClick={() => {
                  setActiveView(item.id);
                  if (item.id === "tests" && !testSuite && !isRunningTests) {
                    void runTestSuite();
                  }
                }}
                className={`relative py-3.5 transition-colors whitespace-nowrap shrink-0 cursor-pointer ${
                  active ? "text-[#E6EDF3]" : "text-[#8B98AC] hover:text-[#E6EDF3]"
                }`}
              >
                {item.label}
                {active && (
                  <span className="absolute inset-x-0 bottom-0 h-[2px] bg-sky-400" />
                )}
              </button>
            );
          })}
        </nav>

        {/* Zone 3: 1 primary action */}
        <div className="flex items-center shrink-0">
          <button
            onClick={() => {
              if (activeView !== "editor" && activeView !== "inspector") {
                setActiveView("editor");
              }
              void executeCode();
            }}
            disabled={isRunning}
            title="Run DPL program (Ctrl+Enter)"
            className="inline-flex items-center gap-1.5 rounded-md bg-sky-500 px-4 py-1.5 text-xs font-semibold text-[#07111A] hover:bg-sky-400 transition-colors disabled:opacity-60 whitespace-nowrap shrink-0 cursor-pointer"
          >
            {isRunning ? (
              <RotateCw className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Play className="h-3.5 w-3.5 fill-current" />
            )}
            {isRunning ? "Running" : "Run"}
          </button>
        </div>
      </header>

      {/* Main Content Area */}
      {activeView === "editor" && (
        <div className="flex flex-1 min-h-0 overflow-hidden">
          {/* Left Project & Examples Sidebar */}
          <aside className="hidden md:flex w-62 shrink-0 flex-col border-r border-[#1F2735] bg-[#0E131B] overflow-hidden">
            <div className="flex items-center justify-between border-b border-[#1F2735] px-4 py-3">
              <span className="text-xs font-semibold text-[#C9D3E0]">Workspace</span>
              <div className="flex items-center gap-1">
                <button
                  onClick={handleNewProject}
                  title="New DPL file"
                  aria-label="New DPL file"
                  className="rounded p-1.5 text-[#8B98AC] hover:bg-[#19212E] hover:text-[#E6EDF3] cursor-pointer"
                >
                  <FolderPlus className="h-3.5 w-3.5" />
                </button>
                <button
                  onClick={() => importInputRef.current?.click()}
                  title="Import .dpl file"
                  aria-label="Import .dpl file"
                  className="rounded p-1.5 text-[#8B98AC] hover:bg-[#19212E] hover:text-[#E6EDF3] cursor-pointer"
                >
                  <Upload className="h-3.5 w-3.5" />
                </button>
                <input
                  ref={importInputRef}
                  type="file"
                  accept=".dpl,.txt"
                  onChange={handleImportDpl}
                  className="hidden"
                />
              </div>
            </div>

            <div className="flex-1 overflow-y-auto px-2 py-3 space-y-6">
              {/* Saved Projects */}
              <div>
                <div className="px-2 pb-1.5 text-[11px] font-medium text-[#6E7A8E]">
                  Saved Projects
                </div>
                {projects.length === 0 ? (
                  <p className="px-2 py-1 text-xs text-[#5A6678]">
                    Click Save to store projects in your browser.
                  </p>
                ) : (
                  <ul className="space-y-0.5">
                    {projects.map((proj) => {
                      const active = activeProjectId === proj.id;
                      return (
                        <li key={proj.id}>
                          <button
                            onClick={() => handleLoadSaved(proj)}
                            className={`group flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left text-xs transition-colors cursor-pointer ${
                              active
                                ? "bg-[#192231] text-[#E6EDF3]"
                                : "text-[#9BA7B8] hover:bg-[#151C28] hover:text-[#E6EDF3]"
                            }`}
                          >
                            <span className="flex items-center gap-2 truncate font-mono">
                              <FileCode2 className="h-3.5 w-3.5 shrink-0 text-sky-400" />
                              <span className="truncate">{proj.name}</span>
                            </span>
                            <span
                              role="button"
                              tabIndex={0}
                              onClick={(e) => handleDeleteSaved(proj.id, e)}
                              onKeyDown={(e) => {
                                if (e.key === "Enter") {
                                  handleDeleteSaved(proj.id, e as unknown as React.MouseEvent);
                                }
                              }}
                              aria-label={`Delete ${proj.name}`}
                              className="opacity-0 group-hover:opacity-100 rounded p-0.5 text-[#6E7A8E] hover:text-rose-400"
                            >
                              <Trash2 className="h-3 w-3" />
                            </span>
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>

              {/* Example Programs */}
              <div>
                <div className="px-2 pb-1.5 text-[11px] font-medium text-[#6E7A8E]">
                  Example Programs
                </div>
                <ul className="space-y-0.5">
                  {EXAMPLE_PROGRAMS.map((ex) => {
                    const active = !activeProjectId && fileName === ex.name;
                    return (
                      <li key={ex.id}>
                        <button
                          onClick={() => handleLoadExample(ex.id)}
                          title={ex.summary}
                          className={`flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs transition-colors cursor-pointer ${
                            active
                              ? "bg-[#192231] text-[#E6EDF3]"
                              : "text-[#9BA7B8] hover:bg-[#151C28] hover:text-[#E6EDF3]"
                          }`}
                        >
                          <FileCode2
                            className={`h-3.5 w-3.5 shrink-0 ${
                              ex.id === "error-demo" ? "text-amber-400" : "text-[#6E7A8E]"
                            }`}
                          />
                          <span className="truncate font-mono">{ex.name}</span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </div>
            </div>
          </aside>

          {/* Center Editor + Bottom Terminal Split */}
          <main className="flex flex-1 min-w-0 flex-col overflow-hidden">
            {/* File toolbar */}
            <div className="flex h-10 shrink-0 items-center justify-between gap-4 border-b border-[#1F2735] bg-[#111620] px-4">
              <div className="flex items-center gap-2 min-w-0">
                <input
                  type="text"
                  value={fileName}
                  onChange={(e) => {
                    setFileName(e.target.value);
                    setIsDirty(true);
                  }}
                  aria-label="Current DPL filename"
                  className="w-48 truncate rounded bg-transparent px-1.5 py-0.5 font-mono text-xs font-medium text-[#E6EDF3] outline-none hover:bg-[#192231] focus:bg-[#192231] focus:ring-1 focus:ring-sky-500/60"
                />
                {isDirty && (
                  <span className="text-[11px] text-[#8B98AC] whitespace-nowrap">Unsaved</span>
                )}
                {saveFeedback && (
                  <span className="text-[11px] text-emerald-400 whitespace-nowrap">
                    {saveFeedback}
                  </span>
                )}
              </div>

              <div className="flex items-center gap-3 text-xs text-[#8B98AC]">
                <div
                  role="group"
                  aria-label="Execution engine mode"
                  className="inline-flex items-center rounded border border-[#232D3F] bg-[#0B0E14] p-0.5 text-[11px] font-mono"
                >
                  <button
                    type="button"
                    onClick={() => setExecutionMode("ast")}
                    title="Execute using reference AST interpreter (default)"
                    className={`rounded-sm px-2 py-0.5 transition-colors cursor-pointer ${
                      executionMode === "ast"
                        ? "bg-[#1C2636] text-[#E6EDF3] font-semibold"
                        : "text-[#7A879B] hover:text-[#C9D3E0]"
                    }`}
                  >
                    AST
                  </button>
                  <button
                    type="button"
                    onClick={() => setExecutionMode("vm")}
                    title="Execute using native Three-Address IR Virtual Machine"
                    className={`rounded-sm px-2 py-0.5 transition-colors cursor-pointer ${
                      executionMode === "vm"
                        ? "bg-sky-500/20 text-sky-300 font-semibold"
                        : "text-[#7A879B] hover:text-[#C9D3E0]"
                    }`}
                  >
                    VM
                  </button>
                </div>
                <span className="hidden sm:inline font-mono tabular-nums text-[11px]">
                  Ln {cursor.line}, Col {cursor.col}
                </span>
                <button
                  onClick={handleSaveProject}
                  className="inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs text-[#C9D3E0] hover:bg-[#1C2434] transition-colors cursor-pointer whitespace-nowrap shrink-0"
                >
                  <Save className="h-3.5 w-3.5" />
                  Save
                </button>
                <button
                  onClick={handleExportDpl}
                  title="Download .dpl source file"
                  className="inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs text-[#C9D3E0] hover:bg-[#1C2434] transition-colors cursor-pointer whitespace-nowrap shrink-0"
                >
                  <Download className="h-3.5 w-3.5" />
                  Export
                </button>
                <button
                  onClick={() => setWebExportOpen(true)}
                  title="Compile and export standalone ES2022 web project (.zip)"
                  className="inline-flex items-center gap-1.5 rounded border border-sky-500/30 bg-sky-500/10 px-2.5 py-1 text-xs font-medium text-sky-300 hover:bg-sky-500/20 transition-colors cursor-pointer whitespace-nowrap shrink-0"
                >
                  <Globe className="h-3.5 w-3.5" />
                  Export Web
                </button>
                <button
                  onClick={() => setAndroidExportOpen(true)}
                  title="Export Kotlin & Jetpack Compose Android Studio project (.zip)"
                  className="inline-flex items-center gap-1.5 rounded border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20 transition-colors cursor-pointer whitespace-nowrap shrink-0"
                >
                  <Smartphone className="h-3.5 w-3.5" />
                  Android
                </button>
              </div>
            </div>

            {/* Code Editor */}
            <DplCodeEditor
              code={code}
              onChange={(next) => {
                setCode(next);
                setIsDirty(true);
              }}
              onRun={() => void executeCode()}
              onSave={handleSaveProject}
              errorLines={errorLines}
              warningLines={warningLines}
              cursorLine={cursor.line}
              onCursorChange={(line, col) => setCursor({ line, col })}
            />

            {/* Optional Program Input (stdin) bar shown whenever INPUT is used */}
            {usesInput && (
              <div className="flex shrink-0 flex-col gap-1.5 border-t border-[#1F2735] bg-[#0F141D] px-4 py-2.5 sm:flex-row sm:items-start sm:gap-4">
                <label
                  htmlFor="dpl-stdin"
                  className="pt-1 text-xs font-medium text-[#9BA7B8] whitespace-nowrap shrink-0"
                >
                  Program Input (one line per INPUT)
                </label>
                <textarea
                  id="dpl-stdin"
                  rows={2}
                  value={stdinText}
                  onChange={(e) => setStdinText(e.target.value)}
                  placeholder="Enter values separated by new lines..."
                  className="flex-1 resize-none rounded border border-[#263142] bg-[#0B0E14] px-2.5 py-1.5 font-mono text-xs text-[#E6EDF3] placeholder:text-[#546072] outline-none focus:border-sky-500"
                />
              </div>
            )}

            {/* Output / Error / Variables Terminal */}
            <section className="flex h-60 shrink-0 flex-col border-t border-[#1F2735] bg-[#0E131B]">
              <div className="flex h-9 shrink-0 items-center justify-between border-b border-[#1F2735] bg-[#111620] px-4">
                <div className="flex items-center gap-1">
                  <button
                    onClick={() => setTerminalTab("output")}
                    className={`rounded px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer whitespace-nowrap shrink-0 ${
                      terminalTab === "output"
                        ? "bg-[#1C2434] text-[#E6EDF3]"
                        : "text-[#8B98AC] hover:text-[#E6EDF3]"
                    }`}
                  >
                    Output
                    {result && (
                      <span className="ml-1.5 font-mono tabular-nums text-[#6E7A8E]">
                        {result.output.length}
                      </span>
                    )}
                  </button>
                  <button
                    onClick={() => setTerminalTab("errors")}
                    className={`rounded px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer whitespace-nowrap shrink-0 ${
                      terminalTab === "errors"
                        ? "bg-[#1C2434] text-[#E6EDF3]"
                        : "text-[#8B98AC] hover:text-[#E6EDF3]"
                    }`}
                  >
                    Errors
                    {errorCount > 0 && (
                      <span className="ml-1.5 font-mono tabular-nums text-rose-400">
                        {errorCount}
                      </span>
                    )}
                    {errorCount === 0 && warnCount > 0 && (
                      <span className="ml-1.5 font-mono tabular-nums text-amber-300">
                        {warnCount}
                      </span>
                    )}
                  </button>
                  <button
                    onClick={() => setTerminalTab("variables")}
                    className={`rounded px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer whitespace-nowrap shrink-0 ${
                      terminalTab === "variables"
                        ? "bg-[#1C2434] text-[#E6EDF3]"
                        : "text-[#8B98AC] hover:text-[#E6EDF3]"
                    }`}
                  >
                    Variables
                    {result && result.variables.length > 0 && (
                      <span className="ml-1.5 font-mono tabular-nums text-[#6E7A8E]">
                        {result.variables.length}
                      </span>
                    )}
                  </button>
                </div>

                {result && (
                  <div className="flex items-center gap-2 text-[11px] font-mono tabular-nums text-[#8B98AC]">
                    {result.ok ? (
                      <span className="inline-flex items-center gap-1 text-emerald-400">
                        <CheckCircle2 className="h-3 w-3" />
                        Exited 0
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 text-rose-400">
                        <AlertCircle className="h-3 w-3" />
                        Failed
                      </span>
                    )}
                    <span aria-hidden="true">·</span>
                    <span>{result.steps} steps</span>
                    <span aria-hidden="true">·</span>
                    <span>{result.durationMs.toFixed(2)} ms</span>
                  </div>
                )}
              </div>

              <div className="flex-1 overflow-auto p-4 font-mono text-xs leading-5">
                {terminalTab === "output" && (
                  <>
                    {isRunning && <p className="text-[#8B98AC]">Executing in Python sandbox...</p>}
                    {!isRunning && !result && (
                      <p className="text-[#6E7A8E]">
                        Click Run or press Ctrl+Enter to execute the current program.
                      </p>
                    )}
                    {!isRunning && result && !result.ok && (
                      <p className="text-rose-400">
                        Execution halted ({result.errors.length} error
                        {result.errors.length === 1 ? "" : "s"}). Switch to Errors for line details.
                      </p>
                    )}
                    {!isRunning && result && result.ok && result.output.length === 0 && (
                      <p className="text-[#6E7A8E]">Program finished with no printed output.</p>
                    )}
                    {!isRunning && result && result.output.length > 0 && (
                      <div className="space-y-0.5 text-[#E6EDF3]">
                        {result.output.map((line, i) => (
                          <div key={i} className="whitespace-pre-wrap break-words">
                            {line}
                          </div>
                        ))}
                      </div>
                    )}
                  </>
                )}

                {terminalTab === "errors" && (
                  <div className="space-y-2.5">
                    {(!result || (result.errors.length === 0 && result.warnings.length === 0)) && (
                      <p className="text-[#6E7A8E]">No errors or warnings.</p>
                    )}
                    {result?.errors.map((err, i) => (
                      <div
                        key={`err-${i}`}
                        className="rounded-md border border-rose-500/30 bg-rose-500/8 px-3.5 py-2.5 space-y-1"
                      >
                        <div className="flex items-center gap-2 text-rose-300">
                          <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                          <span className="font-semibold capitalize">{err.stage} error</span>
                          <span className="text-rose-400/70">·</span>
                          <span className="tabular-nums">
                            Line {err.line}, Col {err.column}
                          </span>
                        </div>
                        <p className="text-[#F1F5F9]">{err.message}</p>
                        {err.hint && <p className="text-[11px] text-[#9BA7B8]">Hint: {err.hint}</p>}
                      </div>
                    ))}
                    {result?.warnings.map((w, i) => (
                      <div
                        key={`warn-${i}`}
                        className="rounded-md border border-amber-500/30 bg-amber-500/8 px-3.5 py-2 space-y-0.5"
                      >
                        <div className="flex items-center gap-2 text-amber-300">
                          <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                          <span className="font-semibold capitalize">{w.stage} warning</span>
                          <span className="text-amber-400/70">·</span>
                          <span className="tabular-nums">Line {w.line}</span>
                        </div>
                        <p className="text-[#E6EDF3]">{w.message}</p>
                      </div>
                    ))}
                  </div>
                )}

                {terminalTab === "variables" && (
                  <>
                    {!result || result.variables.length === 0 ? (
                      <p className="text-[#6E7A8E]">
                        No top-level START variables recorded from the last successful run.
                      </p>
                    ) : (
                      <table className="w-full max-w-2xl text-left text-xs">
                        <thead className="border-b border-[#1F2735] text-[#8B98AC]">
                          <tr>
                            <th className="py-1.5 pr-4 font-medium">Name</th>
                            <th className="py-1.5 pr-4 font-medium">Type</th>
                            <th className="py-1.5 font-medium">Value</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[#1A212E] tabular-nums">
                          {result.variables.map((v) => (
                            <tr key={v.name}>
                              <td className="py-1.5 pr-4 text-[#E6EDF3]">{v.name}</td>
                              <td className="py-1.5 pr-4 text-sky-400">{v.type}</td>
                              <td className="py-1.5 text-emerald-300">{v.value}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </>
                )}
              </div>
            </section>
          </main>
        </div>
      )}

      {activeView === "inspector" && (
        <InspectorView
          result={result}
          isRunning={isRunning}
          onRun={() => void executeCode()}
        />
      )}

      {activeView === "bootstrap" && (
        <BootstrapView
          currentCode={code}
          currentFileName={fileName}
          report={bootstrapReport}
          isVerifying={isVerifyingBootstrap}
          onRunBootstrap={() => void runBootstrapVerification()}
          onOpenModuleInEditor={(name, src) => {
            setActiveProjectId(null);
            setFileName(name);
            setCode(src);
            setStdinText("");
            setIsDirty(false);
            setActiveView("editor");
          }}
        />
      )}

      {activeView === "tests" && (
        <TestsView
          suite={testSuite}
          isRunning={isRunningTests}
          onRunTests={() => void runTestSuite()}
        />
      )}

      {activeView === "docs" && <DocsView onLoadSnippet={handleOpenSnippet} />}

      {activeView === "analyze" && <AnalyzeView onOpenDplInEditor={handleOpenSnippet} />}

      <WebExportModal
        open={webExportOpen}
        onClose={() => setWebExportOpen(false)}
        code={code}
        fileName={fileName}
        stdinText={stdinText}
      />

      <AndroidExportModal
        open={androidExportOpen}
        onClose={() => setAndroidExportOpen(false)}
        code={code}
        fileName={fileName}
        stdinText={stdinText}
      />
    </div>
  );
}
