import React, { useRef, useState } from "react";
import { ArrowUpRight, FileText, Loader2, Trash2, Upload } from "lucide-react";
import type { DocAnalyzeMode, DocAnalyzeResponse } from "../types/dpl";

interface AnalyzeViewProps {
  onOpenDplInEditor: (name: string, code: string) => void;
}

const ACCEPTED_EXTENSIONS = [".pdf", ".docx", ".xlsx", ".pptx"];
const ACCEPT_ATTR =
  ".pdf,.docx,.xlsx,.pptx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.openxmlformats-officedocument.presentationml.presentation";
const MAX_BYTES = 15 * 1024 * 1024;

interface HistoryEntry {
  id: string;
  mode: DocAnalyzeMode;
  question: string;
  response: DocAnalyzeResponse;
  createdAt: string;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export const AnalyzeView: React.FC<AnalyzeViewProps> = ({ onOpenDplInEditor }) => {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [mode, setMode] = useState<DocAnalyzeMode>("summarize");
  const [question, setQuestion] = useState("");
  const [isAnalyzing, setIsAnalyzing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [history, setHistory] = useState<HistoryEntry[]>([]);

  const validateAndSelect = (candidate: File | null) => {
    setError(null);
    if (!candidate) return;
    const lower = candidate.name.toLowerCase();
    const validExt = ACCEPTED_EXTENSIONS.some((ext) => lower.endsWith(ext));
    if (!validExt) {
      setError("Unsupported file type. Upload a .pdf, .docx, .xlsx, or .pptx file.");
      return;
    }
    if (candidate.size > MAX_BYTES) {
      setError("File exceeds the 15 MB upload limit.");
      return;
    }
    setFile(candidate);
  };

  const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDragging(false);
    const dropped = e.dataTransfer.files?.[0] ?? null;
    validateAndSelect(dropped);
  };

  const handleAnalyze = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!file) {
      setError("Select a document before running analysis.");
      return;
    }
    if (mode === "qa" && !question.trim()) {
      setError("Enter a question grounded in the uploaded document.");
      return;
    }

    setError(null);
    setIsAnalyzing(true);
    try {
      const formData = new FormData();
      formData.append("file", file);
      formData.append("mode", mode);
      if (question.trim()) {
        formData.append("question", question.trim());
      }

      const res = await fetch("/api/docs/analyze", {
        method: "POST",
        body: formData,
      });
      const data = (await res.json()) as DocAnalyzeResponse;
      if (!res.ok || !data.ok) {
        setError(data.error || `Request failed with status ${res.status}.`);
        return;
      }

      setHistory((prev) => [
        {
          id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
          mode,
          question: question.trim(),
          response: data,
          createdAt: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
        },
        ...prev,
      ]);
      if (mode === "qa") {
        setQuestion("");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error during document analysis.");
    } finally {
      setIsAnalyzing(false);
    }
  };

  const modes: Array<{ id: DocAnalyzeMode; label: string; placeholder: string }> = [
    {
      id: "summarize",
      label: "Summarize",
      placeholder: "Optional focus area (e.g., architecture decisions or deadlines)...",
    },
    {
      id: "extract",
      label: "Extract Data",
      placeholder: "Optional extraction guidance (e.g., financial metrics, specs, dates)...",
    },
    {
      id: "qa",
      label: "Ask Question",
      placeholder: "Ask a specific question grounded in the uploaded document...",
    },
    {
      id: "dpl",
      label: "Generate DPL",
      placeholder: "Optional instruction (e.g., model the pricing rules as DPL functions)...",
    },
  ];

  const activeModeMeta = modes.find((m) => m.id === mode) ?? modes[0];

  return (
    <div className="flex-1 overflow-auto px-6 py-8">
      <div className="mx-auto max-w-4xl space-y-8">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[#E6EDF3]">
            Analyze Documents &amp; Files
          </h1>
          <p className="mt-1.5 text-sm text-[#8B98AC]">
            Upload specifications, reports, spreadsheets, or slide decks to summarize key points,
            extract structured records, ask grounded questions, or draft a runnable DPL v0.1 program.
          </p>
        </div>

        {/* Upload Zone */}
        <form onSubmit={handleAnalyze} className="space-y-5">
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragging(true);
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={handleDrop}
            onClick={() => fileInputRef.current?.click()}
            role="button"
            tabIndex={0}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                fileInputRef.current?.click();
              }
            }}
            className={`flex flex-col items-center justify-center rounded-lg border border-dashed px-6 py-8 text-center transition-colors cursor-pointer ${
              isDragging
                ? "border-sky-400 bg-sky-500/8"
                : "border-[#2B374B] bg-[#111620] hover:border-[#3D4E69]"
            }`}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept={ACCEPT_ATTR}
              onChange={(e) => validateAndSelect(e.target.files?.[0] ?? null)}
              className="hidden"
            />
            {file ? (
              <div className="flex w-full max-w-lg items-center justify-between gap-4 text-left">
                <div className="flex items-center gap-3 min-w-0">
                  <FileText className="h-5 w-5 shrink-0 text-sky-400" />
                  <div className="min-w-0">
                    <div className="truncate text-sm font-medium text-[#E6EDF3]">{file.name}</div>
                    <div className="text-xs text-[#8B98AC] font-mono tabular-nums">
                      {formatBytes(file.size)} · Ready
                    </div>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setFile(null);
                    if (fileInputRef.current) fileInputRef.current.value = "";
                  }}
                  aria-label="Remove uploaded file"
                  className="rounded-md p-2 text-[#8B98AC] hover:bg-[#1C2434] hover:text-rose-400 cursor-pointer shrink-0"
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
            ) : (
              <>
                <Upload className="h-5 w-5 text-[#8B98AC]" />
                <p className="mt-2.5 text-sm font-medium text-[#E6EDF3]">
                  Drop a file here or click to browse
                </p>
                <p className="mt-1 text-xs text-[#8B98AC]">
                  Supports PDF (.pdf), Word (.docx), Excel (.xlsx), and PowerPoint (.pptx) up to 15 MB
                </p>
              </>
            )}
          </div>

          {/* Mode Selector + Prompt */}
          <div className="space-y-3">
            <div className="inline-flex flex-wrap items-center gap-1 rounded-lg border border-[#1F2735] bg-[#111620] p-1">
              {modes.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setMode(m.id)}
                  className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer whitespace-nowrap shrink-0 ${
                    mode === m.id
                      ? "bg-[#1C2434] text-[#E6EDF3]"
                      : "text-[#8B98AC] hover:text-[#E6EDF3]"
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>

            <div className="flex flex-col gap-3 sm:flex-row">
              <input
                type="text"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder={activeModeMeta.placeholder}
                className="flex-1 rounded-lg border border-[#263142] bg-[#0F141D] px-3.5 py-2.5 text-sm text-[#E6EDF3] placeholder:text-[#5E6B7E] outline-none focus:border-sky-500"
              />
              <button
                type="submit"
                disabled={isAnalyzing || !file}
                className="inline-flex items-center justify-center gap-2 rounded-lg bg-sky-500 px-5 py-2.5 text-sm font-medium text-[#07111A] hover:bg-sky-400 transition-colors disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer whitespace-nowrap shrink-0"
              >
                {isAnalyzing && <Loader2 className="h-4 w-4 animate-spin" />}
                {isAnalyzing ? "Analyzing..." : activeModeMeta.label}
              </button>
            </div>
          </div>

          {error && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200">
              {error}
            </div>
          )}
        </form>

        {/* Results History */}
        {history.length > 0 && (
          <div className="space-y-6 pt-2">
            <div className="flex items-center justify-between border-b border-[#1F2735] pb-2">
              <h2 className="text-sm font-semibold text-[#E6EDF3]">Analysis Results</h2>
              <button
                type="button"
                onClick={() => setHistory([])}
                className="text-xs text-[#8B98AC] hover:text-[#E6EDF3] cursor-pointer whitespace-nowrap shrink-0"
              >
                Clear results
              </button>
            </div>

            {history.map((entry) => {
              const { response } = entry;
              return (
                <article
                  key={entry.id}
                  className="rounded-lg border border-[#1F2735] bg-[#111620] p-5 space-y-4"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[#8B98AC]">
                    <div className="flex items-center gap-2">
                      <span className="font-medium text-[#E6EDF3] capitalize">{entry.mode}</span>
                      <span aria-hidden="true">·</span>
                      <span className="font-mono">{response.fileName}</span>
                    </div>
                    <span className="font-mono tabular-nums">{entry.createdAt}</span>
                  </div>

                  {entry.question && (
                    <p className="text-xs text-[#9BA7B8]">
                      Prompt: <span className="text-[#E6EDF3]">{entry.question}</span>
                    </p>
                  )}

                  {entry.mode === "extract" && response.structured && (
                    <div className="space-y-4">
                      <div>
                        <h3 className="text-base font-semibold text-[#E6EDF3]">
                          {response.structured.title || response.fileName}
                        </h3>
                        {response.structured.documentType && (
                          <p className="text-xs text-sky-400 mt-0.5">
                            {response.structured.documentType}
                          </p>
                        )}
                        {response.structured.summary && (
                          <p className="mt-2 text-sm leading-relaxed text-[#CBD5E1]">
                            {response.structured.summary}
                          </p>
                        )}
                      </div>

                      {response.structured.keyPoints && response.structured.keyPoints.length > 0 && (
                        <div>
                          <h4 className="text-xs font-semibold text-[#8B98AC] mb-1.5">Key Points</h4>
                          <ul className="list-disc pl-5 space-y-1 text-xs leading-relaxed text-[#D8E1EC]">
                            {response.structured.keyPoints.map((pt, i) => (
                              <li key={i}>{pt}</li>
                            ))}
                          </ul>
                        </div>
                      )}

                      {response.structured.records && response.structured.records.length > 0 && (
                        <div className="overflow-x-auto rounded-md border border-[#1F2735]">
                          <table className="w-full text-left text-xs">
                            <thead className="bg-[#0B0E14] text-[#8B98AC] border-b border-[#1F2735]">
                              <tr>
                                <th className="px-3 py-2 font-medium">Field</th>
                                <th className="px-3 py-2 font-medium">Value</th>
                                <th className="px-3 py-2 font-medium">Context</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-[#1A212E]">
                              {response.structured.records.map((rec, idx) => (
                                <tr key={idx}>
                                  <td className="px-3 py-2 font-medium text-[#E6EDF3]">
                                    {rec.field}
                                  </td>
                                  <td className="px-3 py-2 font-mono text-sky-300 tabular-nums">
                                    {rec.value}
                                  </td>
                                  <td className="px-3 py-2 text-[#8B98AC]">
                                    {rec.context || "-"}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      )}
                    </div>
                  )}

                  {entry.mode === "dpl" && response.dplCode && (
                    <div className="space-y-3">
                      <div className="flex items-center justify-between">
                        <span className="text-xs text-[#8B98AC]">Generated DPL v0.1 program</span>
                        <button
                          type="button"
                          onClick={() => {
                            const base = (response.fileName || "Generated")
                              .replace(/\.[^.]+$/, "")
                              .replace(/[^a-zA-Z0-9_-]/g, "");
                            onOpenDplInEditor(`${base || "Generated"}.dpl`, response.dplCode!);
                          }}
                          className="inline-flex items-center gap-1.5 rounded-md bg-sky-500/15 px-3 py-1.5 text-xs font-medium text-sky-300 hover:bg-sky-500/25 cursor-pointer whitespace-nowrap shrink-0"
                        >
                          Open in Editor
                          <ArrowUpRight className="h-3.5 w-3.5" />
                        </button>
                      </div>
                      <pre className="overflow-x-auto rounded-md border border-[#1F2735] bg-[#0B0E14] p-4 font-mono text-xs leading-5 text-[#D8E1EC]">
                        {response.dplCode}
                      </pre>
                    </div>
                  )}

                  {(entry.mode === "summarize" || entry.mode === "qa") && response.text && (
                    <div className="whitespace-pre-wrap text-sm leading-relaxed text-[#D8E1EC]">
                      {response.text}
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
