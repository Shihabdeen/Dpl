import React, { useMemo, useRef } from "react";

interface DplCodeEditorProps {
  code: string;
  onChange: (next: string) => void;
  onRun: () => void;
  onSave: () => void;
  errorLines: Set<number>;
  warningLines: Set<number>;
  cursorLine: number;
  onCursorChange: (line: number, column: number) => void;
}

const KEYWORDS_STRUCTURE = new Set(["DOLPHIN", "APP", "IMPORT", "START", "FUNC", "RETURN"]);
const KEYWORDS_CONTROL = new Set(["IF", "ELSE", "REPEAT", "TIMES", "FROM", "TO", "WHILE", "BREAK", "CONTINUE"]);
const KEYWORDS_STMT = new Set(["LET", "SET", "PRINT", "INPUT"]);
const KEYWORDS_LOGIC = new Set(["AND", "OR", "NOT"]);
const KEYWORDS_LITERAL = new Set(["TRUE", "FALSE", "NULL"]);
const BUILTINS = new Set([
  "LEN",
  "TO_NUM",
  "TO_STR",
  "TYPE",
  "ABS",
  "ROUND",
  "PUSH",
  "POP",
  "KEYS",
  "HAS",
  "CHAR_AT",
  "SUBSTR",
  "STR_FIND",
  "JOIN",
  "SPLIT",
  "IS_ALPHA",
  "IS_DIGIT",
  "IS_ALNUM",
  "ORD",
  "CHR",
  "JSON_STR",
]);

interface Segment {
  text: string;
  className: string;
}

function tokenizeLine(line: string): Segment[] {
  const segments: Segment[] = [];
  let i = 0;
  const n = line.length;

  while (i < n) {
    const ch = line[i];

    // Comments: // or #
    if (ch === "#" || (ch === "/" && line[i + 1] === "/")) {
      segments.push({ text: line.slice(i), className: "text-[#6E7A8E] italic" });
      break;
    }

    // Strings: straight " or curly “ ”
    if (ch === '"' || ch === "\u201c") {
      const start = i;
      const open = ch;
      i += 1;
      while (i < n) {
        if (line[i] === "\\" && i + 1 < n) {
          i += 2;
          continue;
        }
        if (line[i] === '"' || (open === "\u201c" && line[i] === "\u201d")) {
          i += 1;
          break;
        }
        i += 1;
      }
      segments.push({ text: line.slice(start, i), className: "text-[#7EE787]" });
      continue;
    }

    // Numbers
    if (ch >= "0" && ch <= "9") {
      const start = i;
      while (i < n && ((line[i] >= "0" && line[i] <= "9") || line[i] === ".")) {
        i += 1;
      }
      segments.push({ text: line.slice(start, i), className: "text-[#F2CC60]" });
      continue;
    }

    // Identifiers / Keywords
    if ((ch >= "A" && ch <= "Z") || (ch >= "a" && ch <= "z") || ch === "_") {
      const start = i;
      while (
        i < n &&
        ((line[i] >= "A" && line[i] <= "Z") ||
          (line[i] >= "a" && line[i] <= "z") ||
          (line[i] >= "0" && line[i] <= "9") ||
          line[i] === "_")
      ) {
        i += 1;
      }
      const word = line.slice(start, i);
      let cls = "text-[#E6EDF3]";
      if (KEYWORDS_STRUCTURE.has(word)) {
        cls = "text-[#38BDF8] font-medium";
      } else if (KEYWORDS_CONTROL.has(word)) {
        cls = "text-[#F472B6] font-medium";
      } else if (KEYWORDS_STMT.has(word)) {
        cls = "text-[#60A5FA] font-medium";
      } else if (KEYWORDS_LOGIC.has(word)) {
        cls = "text-[#C084FC]";
      } else if (KEYWORDS_LITERAL.has(word)) {
        cls = "text-[#FB923C] font-medium";
      } else if (BUILTINS.has(word)) {
        cls = "text-[#2DD4BF]";
      } else if (line[i] === "(") {
        cls = "text-[#93C5FD]";
      }
      segments.push({ text: word, className: cls });
      continue;
    }

    // Operators and delimiters
    if ("+-*/%=!<>{}(),;".includes(ch)) {
      segments.push({ text: ch, className: "text-[#94A3B8]" });
      i += 1;
      continue;
    }

    // Plain whitespace / other
    const start = i;
    while (i < n && (line[i] === " " || line[i] === "\t" || line[i] === "\r")) {
      i += 1;
    }
    if (i === start) {
      i += 1;
    }
    segments.push({ text: line.slice(start, i), className: "text-[#E6EDF3]" });
  }

  return segments;
}

export const DplCodeEditor: React.FC<DplCodeEditorProps> = ({
  code,
  onChange,
  onRun,
  onSave,
  errorLines,
  warningLines,
  cursorLine,
  onCursorChange,
}) => {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const preRef = useRef<HTMLPreElement | null>(null);
  const gutterRef = useRef<HTMLDivElement | null>(null);

  const lines = useMemo(() => code.split("\n"), [code]);
  const highlightedLines = useMemo(() => lines.map((line) => tokenizeLine(line)), [lines]);

  const syncScroll = () => {
    const ta = textareaRef.current;
    if (!ta) return;
    if (preRef.current) {
      preRef.current.scrollTop = ta.scrollTop;
      preRef.current.scrollLeft = ta.scrollLeft;
    }
    if (gutterRef.current) {
      gutterRef.current.scrollTop = ta.scrollTop;
    }
  };

  const updateCursor = () => {
    const ta = textareaRef.current;
    if (!ta) return;
    const before = ta.value.slice(0, ta.selectionStart);
    const split = before.split("\n");
    onCursorChange(split.length, split[split.length - 1].length + 1);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      onRun();
      return;
    }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      onSave();
      return;
    }
    if (e.key === "Tab") {
      e.preventDefault();
      const ta = e.currentTarget;
      const start = ta.selectionStart;
      const end = ta.selectionEnd;
      const next = code.slice(0, start) + "  " + code.slice(end);
      onChange(next);
      requestAnimationFrame(() => {
        if (textareaRef.current) {
          textareaRef.current.selectionStart = start + 2;
          textareaRef.current.selectionEnd = start + 2;
          updateCursor();
        }
      });
    }
  };

  return (
    <div className="relative flex flex-1 min-h-0 bg-[#0B0E14] overflow-hidden">
      {/* Line number gutter */}
      <div
        ref={gutterRef}
        aria-hidden="true"
        className="w-12 shrink-0 select-none overflow-hidden bg-[#0D1118] border-r border-[#1F2735] py-4 text-right dpl-editor-layer tabular-nums"
      >
        {lines.map((_, idx) => {
          const lineNo = idx + 1;
          const isError = errorLines.has(lineNo);
          const isWarn = warningLines.has(lineNo);
          const isActive = cursorLine === lineNo;
          return (
            <div
              key={lineNo}
              className={`pr-3 ${
                isError
                  ? "text-rose-400 bg-rose-500/12 font-medium"
                  : isWarn
                    ? "text-amber-300 bg-amber-500/8"
                    : isActive
                      ? "text-[#C9D3E0] bg-[#161C27]"
                      : "text-[#546072]"
              }`}
            >
              {lineNo}
            </div>
          );
        })}
      </div>

      {/* Synchronized Highlight Layer + Editable Textarea */}
      <div className="relative flex-1 min-w-0 min-h-0 overflow-hidden">
        <pre
          ref={preRef}
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 m-0 overflow-hidden whitespace-pre py-4 px-4 dpl-editor-layer"
        >
          {highlightedLines.map((segments, idx) => {
            const lineNo = idx + 1;
            const isError = errorLines.has(lineNo);
            const isWarn = warningLines.has(lineNo);
            const isActive = cursorLine === lineNo;
            return (
              <div
                key={lineNo}
                className={`min-h-[22px] -mx-4 px-4 ${
                  isError
                    ? "bg-rose-500/12"
                    : isWarn
                      ? "bg-amber-500/8"
                      : isActive
                        ? "bg-[#161C27]/70"
                        : ""
                }`}
              >
                {segments.length === 0 ? (
                  " "
                ) : (
                  segments.map((seg, sIdx) => (
                    <span key={sIdx} className={seg.className}>
                      {seg.text}
                    </span>
                  ))
                )}
              </div>
            );
          })}
        </pre>

        <textarea
          ref={textareaRef}
          value={code}
          onChange={(e) => {
            onChange(e.target.value);
            requestAnimationFrame(updateCursor);
          }}
          onScroll={syncScroll}
          onKeyDown={handleKeyDown}
          onClick={updateCursor}
          onKeyUp={updateCursor}
          spellCheck={false}
          autoCapitalize="off"
          autoComplete="off"
          autoCorrect="off"
          aria-label="Dolphin Language source code editor"
          className="absolute inset-0 h-full w-full resize-none overflow-auto whitespace-pre bg-transparent py-4 px-4 text-transparent caret-sky-400 outline-none dpl-editor-layer focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-sky-500/50"
        />
      </div>
    </div>
  );
};
