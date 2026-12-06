import React, { useState } from "react";
import { Check, Copy, Play } from "lucide-react";
import type { ExecutionResult } from "../types/dpl";

interface InspectorViewProps {
  result: ExecutionResult | null;
  isRunning: boolean;
  onRun: () => void;
}

type StageTab = "tokens" | "ast" | "symbols" | "ir";

export const InspectorView: React.FC<InspectorViewProps> = ({ result, isRunning, onRun }) => {
  const [stage, setStage] = useState<StageTab>("tokens");
  const [copied, setCopied] = useState(false);

  const handleCopy = (content: string) => {
    navigator.clipboard?.writeText(content).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    });
  };

  if (!result) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
        <h2 className="text-lg font-semibold text-[#E6EDF3]">No compiler artifacts yet</h2>
        <p className="mt-2 max-w-md text-sm text-[#8B98AC]">
          Run the current DPL program to inspect its lexer token stream, Abstract Syntax Tree,
          semantic symbol table, and three-address Intermediate Representation.
        </p>
        <button
          onClick={onRun}
          disabled={isRunning}
          className="mt-5 inline-flex items-center gap-2 rounded-lg bg-sky-500 px-4 py-2 text-sm font-medium text-[#07111A] hover:bg-sky-400 transition-colors disabled:opacity-60 cursor-pointer whitespace-nowrap shrink-0"
        >
          <Play className="h-4 w-4" />
          Compile and Run
        </button>
      </div>
    );
  }

  const tokens = result.artifacts?.tokens ?? [];
  const symbols = result.artifacts?.symbols ?? [];
  const ir = result.artifacts?.ir ?? [];
  const ast = result.artifacts?.ast;

  const tabs: Array<{ id: StageTab; label: string; count: number | string }> = [
    { id: "tokens", label: "Tokens", count: tokens.length },
    { id: "ast", label: "AST", count: ast ? "Tree" : "None" },
    { id: "symbols", label: "Semantics", count: symbols.length },
    { id: "ir", label: "IR", count: ir.length },
  ];

  const irDisassembly = ir
    .map((ins) => `${String(ins.index).padStart(3, "0")}  ${ins.text}`)
    .join("\n");

  return (
    <div className="flex flex-1 flex-col min-h-0 overflow-hidden">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[#1F2735] bg-[#111620] px-6 py-3">
        <div className="flex items-center gap-1 rounded-lg bg-[#0B0E14] p-1 border border-[#1F2735]">
          {tabs.map((t) => (
            <button
              key={t.id}
              onClick={() => setStage(t.id)}
              className={`px-3 py-1.5 text-xs font-medium rounded-md transition-colors cursor-pointer whitespace-nowrap shrink-0 ${
                stage === t.id
                  ? "bg-[#1C2434] text-[#E6EDF3]"
                  : "text-[#8B98AC] hover:text-[#E6EDF3]"
              }`}
            >
              {t.label} <span className="ml-1 font-mono tabular-nums text-[#6E7A8E]">{t.count}</span>
            </button>
          ))}
        </div>

        <div className="flex items-center gap-4 text-xs text-[#8B98AC] tabular-nums">
          <span>{result.appName ? `APP "${result.appName}"` : "Incomplete parse"}</span>
          <span aria-hidden="true">·</span>
          <span>{result.durationMs.toFixed(2)} ms</span>
          <span aria-hidden="true">·</span>
          <span className={result.ok ? "text-emerald-400" : "text-rose-400"}>
            {result.ok ? "Compiled" : `${result.errors.length} error(s)`}
          </span>
        </div>
      </div>

      {/* Stage Content */}
      <div className="flex-1 overflow-auto p-6">
        {stage === "tokens" && (
          <div className="max-w-5xl">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[#E6EDF3]">Lexer Token Stream</h2>
              <span className="text-xs text-[#8B98AC] font-mono tabular-nums">
                {tokens.length} non-whitespace tokens
              </span>
            </div>
            {tokens.length === 0 ? (
              <p className="text-sm text-[#8B98AC]">No tokens produced.</p>
            ) : (
              <div className="overflow-x-auto border border-[#1F2735] rounded-lg">
                <table className="w-full text-left text-xs font-mono">
                  <thead className="bg-[#111620] text-[#8B98AC] border-b border-[#1F2735]">
                    <tr>
                      <th className="px-4 py-2.5 font-medium w-16">#</th>
                      <th className="px-4 py-2.5 font-medium">Token Type</th>
                      <th className="px-4 py-2.5 font-medium">Lexeme</th>
                      <th className="px-4 py-2.5 font-medium text-right w-24">Line : Col</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#1A212E] tabular-nums">
                    {tokens.map((tok, i) => (
                      <tr key={`${tok.line}-${tok.column}-${i}`} className="hover:bg-[#131924]">
                        <td className="px-4 py-2 text-[#6E7A8E]">{i}</td>
                        <td className="px-4 py-2 text-sky-400">{tok.type}</td>
                        <td className="px-4 py-2 text-[#E6EDF3]">{tok.lexeme}</td>
                        <td className="px-4 py-2 text-right text-[#8B98AC]">
                          {tok.line}:{tok.column}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {stage === "ast" && (
          <div className="max-w-5xl">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[#E6EDF3]">Abstract Syntax Tree (AST)</h2>
              {ast && (
                <button
                  onClick={() => handleCopy(JSON.stringify(ast, null, 2))}
                  className="inline-flex items-center gap-1.5 rounded-md border border-[#263142] px-3 py-1.5 text-xs text-[#C9D3E0] hover:bg-[#171D2A] cursor-pointer whitespace-nowrap shrink-0"
                >
                  {copied ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
                  {copied ? "Copied" : "Copy JSON"}
                </button>
              )}
            </div>
            {ast ? (
              <pre className="overflow-x-auto rounded-lg border border-[#1F2735] bg-[#0F141D] p-4 text-xs leading-5 font-mono text-[#CBD5E1]">
                {JSON.stringify(ast, null, 2)}
              </pre>
            ) : (
              <p className="text-sm text-[#8B98AC]">
                AST generation halted due to a lexer or parser error. Fix syntax errors and re-run.
              </p>
            )}
          </div>
        )}

        {stage === "symbols" && (
          <div className="max-w-5xl space-y-6">
            <div>
              <h2 className="mb-3 text-sm font-semibold text-[#E6EDF3]">Semantic Symbol Table</h2>
              {symbols.length === 0 ? (
                <p className="text-sm text-[#8B98AC]">No symbols declared in this program.</p>
              ) : (
                <div className="overflow-x-auto border border-[#1F2735] rounded-lg">
                  <table className="w-full text-left text-xs font-mono">
                    <thead className="bg-[#111620] text-[#8B98AC] border-b border-[#1F2735]">
                      <tr>
                        <th className="px-4 py-2.5 font-medium">Identifier</th>
                        <th className="px-4 py-2.5 font-medium">Kind</th>
                        <th className="px-4 py-2.5 font-medium">Scope</th>
                        <th className="px-4 py-2.5 font-medium text-right">Arity</th>
                        <th className="px-4 py-2.5 font-medium text-right">Line</th>
                        <th className="px-4 py-2.5 font-medium text-right">Referenced</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#1A212E] tabular-nums">
                      {symbols.map((sym, idx) => (
                        <tr key={`${sym.scope}-${sym.name}-${idx}`} className="hover:bg-[#131924]">
                          <td className="px-4 py-2 text-[#E6EDF3] font-medium">{sym.name}</td>
                          <td className="px-4 py-2 text-sky-400">{sym.kind}</td>
                          <td className="px-4 py-2 text-[#8B98AC]">{sym.scope}</td>
                          <td className="px-4 py-2 text-right text-[#8B98AC]">
                            {sym.arity === null ? "-" : sym.arity}
                          </td>
                          <td className="px-4 py-2 text-right text-[#8B98AC]">{sym.line}</td>
                          <td className="px-4 py-2 text-right">
                            <span className={sym.used ? "text-emerald-400" : "text-amber-300"}>
                              {sym.used ? "Yes" : "No"}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            {result.warnings.length > 0 && (
              <div>
                <h3 className="mb-2 text-sm font-semibold text-amber-300">Warnings</h3>
                <div className="divide-y divide-[#1F2735] rounded-lg border border-[#1F2735] bg-[#111620]">
                  {result.warnings.map((w, i) => (
                    <div key={i} className="px-4 py-3 text-xs">
                      <span className="font-mono text-amber-300 tabular-nums">Line {w.line}</span>
                      <span className="mx-2 text-[#546072]">·</span>
                      <span className="text-[#E6EDF3]">{w.message}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {stage === "ir" && (
          <div className="max-w-5xl">
            <div className="mb-3 flex items-center justify-between">
              <div>
                <h2 className="text-sm font-semibold text-[#E6EDF3]">
                  Three-Address Intermediate Representation (IR)
                </h2>
                <p className="mt-0.5 text-xs text-[#8B98AC]">
                  Target-independent instruction list designed for future Android, Web, and native backends.
                </p>
              </div>
              {ir.length > 0 && (
                <button
                  onClick={() => handleCopy(irDisassembly)}
                  className="inline-flex items-center gap-1.5 rounded-md border border-[#263142] px-3 py-1.5 text-xs text-[#C9D3E0] hover:bg-[#171D2A] cursor-pointer whitespace-nowrap shrink-0"
                >
                  {copied ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
                  {copied ? "Copied" : "Copy IR"}
                </button>
              )}
            </div>
            {ir.length === 0 ? (
              <p className="text-sm text-[#8B98AC]">
                IR is generated only after semantic validation succeeds.
              </p>
            ) : (
              <div className="overflow-x-auto border border-[#1F2735] rounded-lg">
                <table className="w-full text-left text-xs font-mono">
                  <thead className="bg-[#111620] text-[#8B98AC] border-b border-[#1F2735]">
                    <tr>
                      <th className="px-4 py-2.5 font-medium w-16">Addr</th>
                      <th className="px-4 py-2.5 font-medium w-36">Opcode</th>
                      <th className="px-4 py-2.5 font-medium">Instruction</th>
                      <th className="px-4 py-2.5 font-medium text-right w-20">Line</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#1A212E] tabular-nums">
                    {ir.map((ins) => (
                      <tr key={ins.index} className="hover:bg-[#131924]">
                        <td className="px-4 py-2 text-[#6E7A8E]">
                          {String(ins.index).padStart(3, "0")}
                        </td>
                        <td className="px-4 py-2 text-teal-400">{ins.op}</td>
                        <td className="px-4 py-2 text-[#E6EDF3]">{ins.text}</td>
                        <td className="px-4 py-2 text-right text-[#8B98AC]">{ins.line}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
