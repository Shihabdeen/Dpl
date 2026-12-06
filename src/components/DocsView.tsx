import React from "react";
import { ArrowUpRight } from "lucide-react";
import { BUILTIN_DOCS, FUTURE_INTERFACES } from "../data/examples";

interface DocsViewProps {
  onLoadSnippet: (name: string, code: string) => void;
}

const SNIPPETS = [
  {
    title: "01. Program Header & Entry Block",
    description:
      "Every DPL v0.1 source file starts with a version declaration, an APP name in quotes (straight or curly quotes supported), and a single START block.",
    code: `DOLPHIN 1.0

APP "FirstProgram"

START {
  LET name = "Dolphin"
  LET version = 1
  PRINT name
  PRINT version
}`,
  },
  {
    title: "02. Variables, Types & Comments",
    description:
      "Use LET to declare variables in the current scope. Reassign with SET or direct assignment. Comments begin with // or #.",
    code: `DOLPHIN 1.0
APP "Types"
START {
  // Supported primitive types
  LET count = 12
  LET ratio = 0.75
  LET label = "Active"
  LET enabled = TRUE
  SET count = count + 8
  PRINT label, count, ratio, enabled
}`,
  },
  {
    title: "03. Conditionals & Loops",
    description:
      "Branch with IF / ELSE IF / ELSE and iterate with REPEAT count loops or REPEAT range loops (inclusive bounds).",
    code: `DOLPHIN 1.0
APP "ControlFlow"
START {
  REPEAT i FROM 1 TO 4 {
    IF i % 2 == 0 {
      PRINT i, "is even"
    } ELSE {
      PRINT i, "is odd"
    }
  }
  REPEAT 2 TIMES {
    PRINT "Done check"
  }
}`,
  },
  {
    title: "04. Functions & Return Values",
    description:
      "Define reusable functions with FUNC and return values with RETURN. Top-level functions are hoisted and support recursion.",
    code: `DOLPHIN 1.0
APP "Functions"
FUNC area(width, height) {
  RETURN width * height
}
START {
  PRINT "Area:", area(6, 9)
}`,
  },
];

export const DocsView: React.FC<DocsViewProps> = ({ onLoadSnippet }) => {
  return (
    <div className="flex-1 overflow-auto px-6 py-8">
      <div className="mx-auto max-w-4xl space-y-12">
        {/* Intro */}
        <section>
          <h1 className="text-2xl font-semibold tracking-tight text-[#E6EDF3]">
            Dolphin Language Reference
          </h1>
          <p className="mt-2 text-sm leading-relaxed text-[#9BA7B8]">
            DPL Core v0.1 is a clean, readable imperative language compiled by a five-stage Python
            pipeline: Lexer, Recursive-Descent Parser, Semantic Analyzer, Three-Address IR
            Generator, and a sandboxed Interpreter. Keywords are strictly uppercase for clear visual
            distinction from user identifiers.
          </p>
        </section>

        {/* Core Syntax */}
        <section className="space-y-6">
          <h2 className="text-base font-semibold text-[#E6EDF3] border-b border-[#1F2735] pb-2">
            Core Syntax & Examples
          </h2>
          <div className="space-y-6">
            {SNIPPETS.map((s) => (
              <div key={s.title} className="space-y-2.5">
                <div className="flex items-center justify-between gap-4">
                  <h3 className="text-sm font-semibold text-[#E6EDF3]">{s.title}</h3>
                  <button
                    onClick={() => onLoadSnippet(`${s.title.slice(4).replace(/[^a-zA-Z0-9]/g, "")}.dpl`, s.code)}
                    className="inline-flex items-center gap-1 text-xs font-medium text-sky-400 hover:text-sky-300 cursor-pointer whitespace-nowrap shrink-0"
                  >
                    Try in Editor
                    <ArrowUpRight className="h-3.5 w-3.5" />
                  </button>
                </div>
                <p className="text-xs leading-relaxed text-[#8B98AC]">{s.description}</p>
                <pre className="overflow-x-auto rounded-lg border border-[#1F2735] bg-[#111620] p-4 font-mono text-xs leading-5 text-[#D8E1EC]">
                  {s.code}
                </pre>
              </div>
            ))}
          </div>
        </section>

        {/* Built-in Functions */}
        <section className="space-y-3">
          <h2 className="text-base font-semibold text-[#E6EDF3] border-b border-[#1F2735] pb-2">
            Built-in Functions
          </h2>
          <div className="overflow-x-auto rounded-lg border border-[#1F2735]">
            <table className="w-full text-left text-xs">
              <thead className="bg-[#111620] text-[#8B98AC] border-b border-[#1F2735]">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Signature</th>
                  <th className="px-4 py-2.5 font-medium w-20">Args</th>
                  <th className="px-4 py-2.5 font-medium w-28">Returns</th>
                  <th className="px-4 py-2.5 font-medium">Description</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1A212E] tabular-nums">
                {BUILTIN_DOCS.map((fn) => (
                  <tr key={fn.name} className="hover:bg-[#131924]">
                    <td className="px-4 py-2.5 font-mono text-teal-400">{fn.name}</td>
                    <td className="px-4 py-2.5 font-mono text-[#8B98AC]">{fn.args}</td>
                    <td className="px-4 py-2.5 font-mono text-sky-400">{fn.returns}</td>
                    <td className="px-4 py-2.5 text-[#CBD5E1]">{fn.description}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        {/* Operator Precedence & Sandbox Limits */}
        <section className="grid grid-cols-1 gap-8 md:grid-cols-2">
          <div className="space-y-3">
            <h2 className="text-base font-semibold text-[#E6EDF3] border-b border-[#1F2735] pb-2">
              Operator Precedence (High to Low)
            </h2>
            <ol className="space-y-2 text-xs text-[#CBD5E1] font-mono">
              <li className="flex justify-between border-b border-[#1A212E] pb-1.5">
                <span className="text-[#8B98AC]">1. Grouping / Calls</span>
                <span>(expr), fn(...)</span>
              </li>
              <li className="flex justify-between border-b border-[#1A212E] pb-1.5">
                <span className="text-[#8B98AC]">2. Unary</span>
                <span>-x, NOT x</span>
              </li>
              <li className="flex justify-between border-b border-[#1A212E] pb-1.5">
                <span className="text-[#8B98AC]">3. Multiplicative</span>
                <span>*, /, %</span>
              </li>
              <li className="flex justify-between border-b border-[#1A212E] pb-1.5">
                <span className="text-[#8B98AC]">4. Additive</span>
                <span>+, -</span>
              </li>
              <li className="flex justify-between border-b border-[#1A212E] pb-1.5">
                <span className="text-[#8B98AC]">5. Comparison</span>
                <span>&lt;, &lt;=, &gt;, &gt;=</span>
              </li>
              <li className="flex justify-between border-b border-[#1A212E] pb-1.5">
                <span className="text-[#8B98AC]">6. Equality</span>
                <span>==, !=</span>
              </li>
              <li className="flex justify-between border-b border-[#1A212E] pb-1.5">
                <span className="text-[#8B98AC]">7. Logical AND / OR</span>
                <span>AND, OR</span>
              </li>
            </ol>
          </div>

          <div className="space-y-3">
            <h2 className="text-base font-semibold text-[#E6EDF3] border-b border-[#1F2735] pb-2">
              Execution Sandbox Limits
            </h2>
            <dl className="space-y-2 text-xs font-mono tabular-nums">
              <div className="flex justify-between border-b border-[#1A212E] pb-1.5">
                <dt className="text-[#8B98AC]">Subprocess Timeout</dt>
                <dd className="text-[#E6EDF3]">3.5 s wall / 2.0 s CPU</dd>
              </div>
              <div className="flex justify-between border-b border-[#1A212E] pb-1.5">
                <dt className="text-[#8B98AC]">Max Execution Steps</dt>
                <dd className="text-[#E6EDF3]">50,000</dd>
              </div>
              <div className="flex justify-between border-b border-[#1A212E] pb-1.5">
                <dt className="text-[#8B98AC]">Max Loop Iterations</dt>
                <dd className="text-[#E6EDF3]">10,000</dd>
              </div>
              <div className="flex justify-between border-b border-[#1A212E] pb-1.5">
                <dt className="text-[#8B98AC]">Max Call Stack Depth</dt>
                <dd className="text-[#E6EDF3]">64 frames</dd>
              </div>
              <div className="flex justify-between border-b border-[#1A212E] pb-1.5">
                <dt className="text-[#8B98AC]">Max Output Lines</dt>
                <dd className="text-[#E6EDF3]">1,000 lines</dd>
              </div>
              <div className="flex justify-between border-b border-[#1A212E] pb-1.5">
                <dt className="text-[#8B98AC]">Filesystem Writes</dt>
                <dd className="text-[#E6EDF3]">Disabled (RLIMIT_FSIZE=0)</dd>
              </div>
              <div className="flex justify-between border-b border-[#1A212E] pb-1.5">
                <dt className="text-[#8B98AC]">Max Source Size</dt>
                <dd className="text-[#E6EDF3]">64 KB</dd>
              </div>
            </dl>
          </div>
        </section>

        {/* Future Architecture Roadmap */}
        <section className="space-y-4">
          <div className="border-b border-[#1F2735] pb-2">
            <h2 className="text-base font-semibold text-[#E6EDF3]">
              Future Extension Interfaces
            </h2>
            <p className="mt-1 text-xs text-[#8B98AC]">
              Abstract Python contracts defined in <code className="font-mono text-[#CBD5E1]">dpl/extensions.py</code>.
              Only Core v0.1 is currently implemented; target backends will compile progressively from the DPL IR.
            </p>
          </div>
          <div className="divide-y divide-[#1F2735] border border-[#1F2735] rounded-lg bg-[#111620]">
            {FUTURE_INTERFACES.map((item) => (
              <div key={item.name} className="p-4 space-y-1">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono text-sm font-medium text-[#E6EDF3]">{item.name}</span>
                  <span className="text-xs text-[#8B98AC]">
                    {item.status} · <span className="font-mono">{item.file}</span>
                  </span>
                </div>
                <p className="text-xs text-[#9BA7B8] leading-relaxed">{item.description}</p>
                <p className="text-[11px] font-mono text-[#6E7A8E] pt-0.5">{item.methods}</p>
              </div>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
};
