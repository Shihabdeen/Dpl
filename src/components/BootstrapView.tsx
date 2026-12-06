import React, { useEffect, useState } from "react";
import { ArrowUpRight, CheckCircle2, GitCompareArrows, Play, RotateCw, XCircle } from "lucide-react";
import type { BootstrapReport, CompareReport, SelfHostModuleFile } from "../types/dpl";

interface BootstrapViewProps {
  currentCode: string;
  currentFileName: string;
  report: BootstrapReport | null;
  isVerifying: boolean;
  onRunBootstrap: () => void;
  onOpenModuleInEditor: (name: string, code: string) => void;
}

export const BootstrapView: React.FC<BootstrapViewProps> = ({
  currentCode,
  currentFileName,
  report,
  isVerifying,
  onRunBootstrap,
  onOpenModuleInEditor,
}) => {
  const [modules, setModules] = useState<SelfHostModuleFile[]>([]);
  const [compare, setCompare] = useState<CompareReport | null>(null);
  const [isComparing, setIsComparing] = useState(false);

  useEffect(() => {
    fetch("/api/bootstrap/modules")
      .then((r) => r.json())
      .then((data) => {
        if (data?.ok && Array.isArray(data.modules)) {
          setModules(data.modules);
        }
      })
      .catch(() => {
        // Ignore silent fetch error
      });
  }, []);

  const handleCompareCurrent = async () => {
    setIsComparing(true);
    setCompare(null);
    const isLibraryModule =
      modules.some((m) => m.name === currentFileName) && currentFileName !== "compiler.dpl";
    try {
      const res = await fetch("/api/bootstrap/compare", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          code: currentCode,
          compileMode: isLibraryModule ? "module" : "program",
        }),
      });
      const data = (await res.json()) as CompareReport;
      setCompare(data);
    } catch (err) {
      setCompare({
        ok: false,
        error: err instanceof Error ? err.message : "Comparison request failed.",
      });
    } finally {
      setIsComparing(false);
    }
  };

  return (
    <div className="flex flex-1 flex-col min-h-0 overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[#1F2735] bg-[#111620] px-6 py-4">
        <div>
          <h1 className="text-base font-semibold text-[#E6EDF3]">
            Self-Hosting Compiler Bootstrap
          </h1>
          <p className="mt-0.5 text-xs text-[#8B98AC]">
            Verifies equivalence between Compiler A (Python reference) and Compiler B (DPL compiler
            written in DPL) across Stage 0, Stage 1, and Stage 2 fixpoint runs.
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <button
            onClick={handleCompareCurrent}
            disabled={isComparing}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#2A3649] bg-[#151C28] px-3.5 py-2 text-xs font-medium text-[#E6EDF3] hover:bg-[#1C2536] transition-colors disabled:opacity-60 cursor-pointer whitespace-nowrap shrink-0"
          >
            {isComparing ? (
              <RotateCw className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <GitCompareArrows className="h-3.5 w-3.5 text-sky-400" />
            )}
            Compare {currentFileName}
          </button>
          <button
            onClick={onRunBootstrap}
            disabled={isVerifying}
            className="inline-flex items-center gap-1.5 rounded-lg bg-sky-500 px-4 py-2 text-xs font-semibold text-[#07111A] hover:bg-sky-400 transition-colors disabled:opacity-60 cursor-pointer whitespace-nowrap shrink-0"
          >
            {isVerifying ? (
              <RotateCw className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Play className="h-3.5 w-3.5 fill-current" />
            )}
            {isVerifying ? "Bootstrapping..." : "Verify Bootstrap"}
          </button>
        </div>
      </div>

      <div className="flex-1 overflow-auto p-6">
        <div className="mx-auto max-w-6xl space-y-8">
          {/* Active editor differential comparison */}
          {compare && (
            <section className="rounded-lg border border-[#1F2735] bg-[#111620] p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-xs font-semibold text-[#E6EDF3]">
                  Differential Check · <span className="font-mono">{currentFileName}</span>
                </h2>
                {compare.error ? (
                  <span className="text-xs text-rose-400">{compare.error}</span>
                ) : (
                  <span
                    className={`inline-flex items-center gap-1.5 text-xs font-medium ${
                      compare.equivalent ? "text-emerald-400" : "text-rose-400"
                    }`}
                  >
                    {compare.equivalent ? (
                      <CheckCircle2 className="h-3.5 w-3.5" />
                    ) : (
                      <XCircle className="h-3.5 w-3.5" />
                    )}
                    {compare.equivalent ? "Normalized IR Identical" : "Output Mismatch"}
                  </span>
                )}
              </div>

              {compare.compilerA && compare.compilerB && (
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2 text-xs font-mono tabular-nums">
                  <div className="rounded-md border border-[#1F2735] bg-[#0B0E14] p-3 space-y-1">
                    <div className="text-[#8B98AC]">Compiler A · {compare.compilerA.compiler}</div>
                    <div className="text-[#E6EDF3]">
                      Status: {compare.compilerA.ok ? "OK" : `Error (${compare.compilerA.stageFailed})`} ·{" "}
                      {compare.compilerA.irCount} IR ops · {compare.compilerA.durationMs.toFixed(2)} ms
                    </div>
                    <div className="text-sky-400 truncate">
                      SHA-256: {compare.compilerA.irHash || "n/a"}
                    </div>
                  </div>
                  <div className="rounded-md border border-[#1F2735] bg-[#0B0E14] p-3 space-y-1">
                    <div className="text-[#8B98AC]">Compiler B · {compare.compilerB.compiler}</div>
                    <div className="text-[#E6EDF3]">
                      Status: {compare.compilerB.ok ? "OK" : `Error (${compare.compilerB.stageFailed})`} ·{" "}
                      {compare.compilerB.irCount} IR ops · {compare.compilerB.steps.toLocaleString()} steps ·{" "}
                      {compare.compilerB.durationMs.toFixed(2)} ms
                    </div>
                    <div className="text-teal-400 truncate">
                      SHA-256: {compare.compilerB.irHash || "n/a"}
                    </div>
                  </div>
                </div>
              )}

              {compare.firstDiff != null && (
                <pre className="overflow-x-auto rounded border border-rose-500/30 bg-rose-500/5 p-3 font-mono text-[11px] text-rose-200">
                  {JSON.stringify(compare.firstDiff, null, 2)}
                </pre>
              )}
            </section>
          )}

          {/* Full Bootstrap Fixpoint Results */}
          {report?.error && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">
              {report.error}
            </div>
          )}

          {!report && !isVerifying && (
            <section className="rounded-lg border border-[#1F2735] bg-[#111620] p-8 text-center">
              <h2 className="text-base font-semibold text-[#E6EDF3]">
                Run Phase 9 Self-Hosting Verification
              </h2>
              <p className="mx-auto mt-2 max-w-xl text-sm text-[#8B98AC]">
                Compiles the canonical feature corpus with both Python (Compiler A) and DPL
                (Compiler B), then compiles all 6 self-hosting <code className="font-mono">.dpl</code>{" "}
                modules through Stage 0, Stage 1, and Stage 2 to verify deterministic SHA-256 fixpoint
                equality.
              </p>
              <button
                onClick={onRunBootstrap}
                className="mt-5 inline-flex items-center gap-2 rounded-lg bg-sky-500 px-4 py-2 text-sm font-medium text-[#07111A] hover:bg-sky-400 cursor-pointer whitespace-nowrap shrink-0"
              >
                <Play className="h-4 w-4 fill-current" />
                Verify Bootstrap Fixpoint
              </button>
            </section>
          )}

          {report && !report.error && (
            <>
              {/* Metrics strip */}
              <div className="flex flex-wrap items-center gap-8 border-b border-[#1F2735] pb-5 tabular-nums">
                <div>
                  <div className="text-xs text-[#8B98AC]">Bootstrap Status</div>
                  <div
                    className={`mt-0.5 inline-flex items-center gap-1.5 text-lg font-semibold ${
                      report.ok ? "text-emerald-400" : "text-rose-400"
                    }`}
                  >
                    {report.ok ? (
                      <CheckCircle2 className="h-4 w-4" />
                    ) : (
                      <XCircle className="h-4 w-4" />
                    )}
                    {report.ok ? "Fixpoint Verified" : "Mismatch Detected"}
                  </div>
                </div>
                <div>
                  <div className="text-xs text-[#8B98AC]">Self-Host Modules</div>
                  <div className="mt-0.5 font-mono text-lg font-semibold text-[#E6EDF3]">
                    {report.modulesFixpoint}/{report.modulesTotal}
                  </div>
                </div>
                <div>
                  <div className="text-xs text-[#8B98AC]">Corpus Parity</div>
                  <div className="mt-0.5 font-mono text-lg font-semibold text-[#E6EDF3]">
                    {report.corpusPassed}/{report.corpusTotal}
                  </div>
                </div>
                <div>
                  <div className="text-xs text-[#8B98AC]">DPL Compiler Size</div>
                  <div className="mt-0.5 font-mono text-lg font-semibold text-[#E6EDF3]">
                    {report.totalSelfHostLines.toLocaleString()} lines
                  </div>
                </div>
                <div>
                  <div className="text-xs text-[#8B98AC]">Total IR Verified</div>
                  <div className="mt-0.5 font-mono text-lg font-semibold text-[#E6EDF3]">
                    {report.totalSelfHostIR.toLocaleString()} ops
                  </div>
                </div>
                <div>
                  <div className="text-xs text-[#8B98AC]">Elapsed</div>
                  <div className="mt-0.5 font-mono text-lg font-semibold text-[#E6EDF3]">
                    {(report.durationMs / 1000).toFixed(2)} s
                  </div>
                </div>
              </div>

              {/* Self-Host Modules Table (Stage 0 -> Stage 1 -> Stage 2) */}
              <section className="space-y-3">
                <div>
                  <h2 className="text-sm font-semibold text-[#E6EDF3]">
                    Self-Compilation Fixpoint (Stage 0 → Stage 1 → Stage 2)
                  </h2>
                  <p className="text-xs text-[#8B98AC]">
                    Stage 0: Python compiles DPL compiler · Stage 1: DPL compiles DPL compiler ·
                    Stage 2: Repeat run verifying determinism.
                  </p>
                </div>
                <div className="overflow-x-auto rounded-lg border border-[#1F2735]">
                  <table className="w-full text-left text-xs font-mono">
                    <thead className="bg-[#111620] text-[#8B98AC] border-b border-[#1F2735]">
                      <tr>
                        <th className="px-4 py-2.5 font-medium">Module</th>
                        <th className="px-4 py-2.5 font-medium text-right">Lines</th>
                        <th className="px-4 py-2.5 font-medium text-right">IR Ops</th>
                        <th className="px-4 py-2.5 font-medium">Stage 0 (Python)</th>
                        <th className="px-4 py-2.5 font-medium">Stage 1 (DPL)</th>
                        <th className="px-4 py-2.5 font-medium">Stage 2 (Repeat)</th>
                        <th className="px-4 py-2.5 font-medium text-right">Fixpoint</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#1A212E] tabular-nums">
                      {report.modules.map((m) => (
                        <tr key={m.module} className="hover:bg-[#131924]">
                          <td className="px-4 py-2.5 text-[#E6EDF3] font-medium">{m.module}</td>
                          <td className="px-4 py-2.5 text-right text-[#8B98AC]">{m.lines}</td>
                          <td className="px-4 py-2.5 text-right text-[#8B98AC]">{m.irCount}</td>
                          <td className="px-4 py-2.5 text-sky-400">{m.stage0Hash}</td>
                          <td className="px-4 py-2.5 text-teal-400">{m.stage1Hash}</td>
                          <td className="px-4 py-2.5 text-teal-400">{m.stage2Hash}</td>
                          <td className="px-4 py-2.5 text-right">
                            <span
                              className={`inline-flex items-center gap-1 font-sans font-medium ${
                                m.fixpoint ? "text-emerald-400" : "text-rose-400"
                              }`}
                            >
                              {m.fixpoint ? (
                                <CheckCircle2 className="h-3.5 w-3.5" />
                              ) : (
                                <XCircle className="h-3.5 w-3.5" />
                              )}
                              {m.fixpoint ? "Exact" : "Diff"}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>

              {/* Corpus Equivalence Table */}
              <section className="space-y-3">
                <h2 className="text-sm font-semibold text-[#E6EDF3]">
                  Canonical Corpus Equivalence (Compiler A vs Compiler B)
                </h2>
                <div className="overflow-x-auto rounded-lg border border-[#1F2735]">
                  <table className="w-full text-left text-xs font-mono">
                    <thead className="bg-[#111620] text-[#8B98AC] border-b border-[#1F2735]">
                      <tr>
                        <th className="px-4 py-2.5 font-medium">Program</th>
                        <th className="px-4 py-2.5 font-medium">Expected</th>
                        <th className="px-4 py-2.5 font-medium text-right">IR Ops</th>
                        <th className="px-4 py-2.5 font-medium">Hash A / B</th>
                        <th className="px-4 py-2.5 font-medium text-right">Steps (B)</th>
                        <th className="px-4 py-2.5 font-medium text-right">Result</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#1A212E] tabular-nums">
                      {report.corpus.map((c) => (
                        <tr key={c.name} className="hover:bg-[#131924]">
                          <td className="px-4 py-2.5 text-[#E6EDF3]">{c.name}</td>
                          <td className="px-4 py-2.5 text-[#8B98AC]">
                            {c.expectOk ? "valid" : `error (${c.stageFailedA})`}
                          </td>
                          <td className="px-4 py-2.5 text-right text-[#8B98AC]">{c.irCount}</td>
                          <td className="px-4 py-2.5 text-sky-400">
                            {c.expectOk ? `${c.irHashA} == ${c.irHashB}` : `${c.stageFailedA} == ${c.stageFailedB}`}
                          </td>
                          <td className="px-4 py-2.5 text-right text-[#8B98AC]">
                            {c.stepsB.toLocaleString()}
                          </td>
                          <td className="px-4 py-2.5 text-right">
                            <span
                              className={`font-sans font-medium ${
                                c.passed ? "text-emerald-400" : "text-rose-400"
                              }`}
                            >
                              {c.passed ? "Match" : "Fail"}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </>
          )}

          {/* Self-Hosting Source Modules Browser */}
          {modules.length > 0 && (
            <section className="space-y-3">
              <div className="border-b border-[#1F2735] pb-2">
                <h2 className="text-sm font-semibold text-[#E6EDF3]">
                  Self-Hosting Compiler Sources (<code className="font-mono text-[#CBD5E1]">dpl/selfhost/</code>)
                </h2>
                <p className="mt-0.5 text-xs text-[#8B98AC]">
                  Inspect any DPL compiler module directly inside the IDE editor. The Python
                  reference compiler remains preserved alongside it.
                </p>
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {modules.map((mod) => (
                  <button
                    key={mod.name}
                    onClick={() => onOpenModuleInEditor(mod.name, mod.code)}
                    className="flex items-center justify-between rounded-lg border border-[#1F2735] bg-[#111620] px-4 py-3 text-left hover:border-[#324158] hover:bg-[#151C28] transition-colors cursor-pointer"
                  >
                    <div>
                      <div className="font-mono text-xs font-medium text-[#E6EDF3]">{mod.name}</div>
                      <div className="mt-0.5 text-[11px] font-mono tabular-nums text-[#8B98AC]">
                        {mod.lines} lines · {(mod.bytes / 1024).toFixed(1)} KB
                      </div>
                    </div>
                    <ArrowUpRight className="h-4 w-4 text-sky-400 shrink-0" />
                  </button>
                ))}
              </div>
            </section>
          )}
        </div>
      </div>
    </div>
  );
};
