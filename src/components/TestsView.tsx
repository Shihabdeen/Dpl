import React, { useState } from "react";
import { CheckCircle2, Play, RotateCw, XCircle } from "lucide-react";
import type { TestSuiteResult } from "../types/dpl";

interface TestsViewProps {
  suite: TestSuiteResult | null;
  isRunning: boolean;
  onRunTests: () => void;
}

export const TestsView: React.FC<TestsViewProps> = ({ suite, isRunning, onRunTests }) => {
  const [filter, setFilter] = useState<"all" | "passed" | "failed">("all");

  const visibleTests =
    suite?.tests.filter((t) => {
      if (filter === "passed") return t.status === "passed";
      if (filter === "failed") return t.status !== "passed";
      return true;
    }) ?? [];

  return (
    <div className="flex flex-1 flex-col min-h-0 overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[#1F2735] bg-[#111620] px-6 py-4">
        <div>
          <h1 className="text-base font-semibold text-[#E6EDF3]">Automated Test Suite</h1>
          <p className="mt-0.5 text-xs text-[#8B98AC]">
            Executes the Python unittest suite against the isolated DPL Core v0.1 compiler and interpreter.
          </p>
        </div>

        <button
          onClick={onRunTests}
          disabled={isRunning}
          className="inline-flex items-center gap-2 rounded-lg bg-sky-500 px-4 py-2 text-xs font-medium text-[#07111A] hover:bg-sky-400 transition-colors disabled:opacity-60 cursor-pointer whitespace-nowrap shrink-0"
        >
          {isRunning ? <RotateCw className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
          {isRunning ? "Running Tests..." : "Run All Tests"}
        </button>
      </div>

      <div className="flex-1 overflow-auto p-6">
        {!suite && !isRunning && (
          <div className="mx-auto mt-16 max-w-md text-center">
            <h2 className="text-base font-semibold text-[#E6EDF3]">Ready to verify DPL Core v0.1</h2>
            <p className="mt-2 text-sm text-[#8B98AC]">
              Covers variables, strings, curly quotes, arithmetic precedence, booleans, IF/ELSE,
              REPEAT count and range loops, recursion, INPUT, built-ins, pipeline artifacts, and
              error diagnostics with line numbers.
            </p>
            <button
              onClick={onRunTests}
              className="mt-5 inline-flex items-center gap-2 rounded-lg border border-[#2A3649] bg-[#151C28] px-4 py-2 text-sm font-medium text-[#E6EDF3] hover:bg-[#1C2536] cursor-pointer whitespace-nowrap shrink-0"
            >
              <Play className="h-4 w-4 text-sky-400" />
              Run Python Test Suite
            </button>
          </div>
        )}

        {suite?.error && (
          <div className="max-w-4xl rounded-lg border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">
            {suite.error}
          </div>
        )}

        {suite && !suite.error && (
          <div className="max-w-5xl space-y-5">
            {/* Summary strip */}
            <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[#1F2735] pb-4">
              <div className="flex items-center gap-6 text-sm tabular-nums">
                <div>
                  <span className="text-xs text-[#8B98AC]">Total</span>
                  <div className="font-mono text-lg font-semibold text-[#E6EDF3]">{suite.total}</div>
                </div>
                <div>
                  <span className="text-xs text-[#8B98AC]">Passed</span>
                  <div className="font-mono text-lg font-semibold text-emerald-400">{suite.passed}</div>
                </div>
                <div>
                  <span className="text-xs text-[#8B98AC]">Failed</span>
                  <div
                    className={`font-mono text-lg font-semibold ${
                      suite.failed > 0 ? "text-rose-400" : "text-[#8B98AC]"
                    }`}
                  >
                    {suite.failed}
                  </div>
                </div>
                <div>
                  <span className="text-xs text-[#8B98AC]">Duration</span>
                  <div className="font-mono text-lg font-semibold text-[#E6EDF3]">
                    {suite.durationMs.toFixed(1)} ms
                  </div>
                </div>
              </div>

              <div className="flex items-center gap-1 rounded-lg bg-[#111620] p-1 border border-[#1F2735]">
                {(["all", "passed", "failed"] as const).map((f) => (
                  <button
                    key={f}
                    onClick={() => setFilter(f)}
                    className={`px-3 py-1 text-xs font-medium capitalize rounded-md transition-colors cursor-pointer whitespace-nowrap shrink-0 ${
                      filter === f
                        ? "bg-[#1C2434] text-[#E6EDF3]"
                        : "text-[#8B98AC] hover:text-[#E6EDF3]"
                    }`}
                  >
                    {f}
                  </button>
                ))}
              </div>
            </div>

            {/* Test table */}
            <div className="overflow-x-auto rounded-lg border border-[#1F2735]">
              <table className="w-full text-left text-xs">
                <thead className="bg-[#111620] text-[#8B98AC] border-b border-[#1F2735]">
                  <tr>
                    <th className="px-4 py-2.5 font-medium w-28">Result</th>
                    <th className="px-4 py-2.5 font-medium">Test Case</th>
                    <th className="px-4 py-2.5 font-medium text-right w-28">Duration</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#1A212E] tabular-nums">
                  {visibleTests.map((t) => (
                    <React.Fragment key={t.name}>
                      <tr className="hover:bg-[#131924]">
                        <td className="px-4 py-2.5">
                          <span
                            className={`inline-flex items-center gap-1.5 font-medium ${
                              t.status === "passed" ? "text-emerald-400" : "text-rose-400"
                            }`}
                          >
                            {t.status === "passed" ? (
                              <CheckCircle2 className="h-3.5 w-3.5" />
                            ) : (
                              <XCircle className="h-3.5 w-3.5" />
                            )}
                            {t.status === "passed" ? "Pass" : "Fail"}
                          </span>
                        </td>
                        <td className="px-4 py-2.5 font-mono text-[#E6EDF3]">
                          {t.name.replace(/^test_/, "").replaceAll("_", " ")}
                          <span className="ml-2 text-[#6E7A8E]">({t.name})</span>
                        </td>
                        <td className="px-4 py-2.5 text-right font-mono text-[#8B98AC]">
                          {t.durationMs.toFixed(2)} ms
                        </td>
                      </tr>
                      {t.detail && (
                        <tr>
                          <td colSpan={3} className="bg-rose-500/5 px-4 py-3">
                            <pre className="overflow-x-auto font-mono text-[11px] leading-5 text-rose-200">
                              {t.detail}
                            </pre>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  ))}
                  {visibleTests.length === 0 && (
                    <tr>
                      <td colSpan={3} className="px-4 py-6 text-center text-[#8B98AC]">
                        No tests match the selected filter.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
