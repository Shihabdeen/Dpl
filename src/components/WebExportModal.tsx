import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Copy,
  Download,
  FileCode2,
  Globe,
  RotateCw,
  ShieldCheck,
  X,
} from "lucide-react";
import type { WebBuildFile, WebCompileResult } from "../types/dpl";
import { createZipBlob } from "../utils/zip";

interface WebExportModalProps {
  open: boolean;
  onClose: () => void;
  code: string;
  fileName: string;
  stdinText: string;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  return `${(bytes / 1024).toFixed(1)} KB`;
}

function slugifyApp(name: string): string {
  const cleaned = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return cleaned || "dolphin-web-app";
}

export const WebExportModal: React.FC<WebExportModalProps> = ({
  open,
  onClose,
  code,
  fileName,
  stdinText,
}) => {
  const [includeSourceMap, setIncludeSourceMap] = useState(true);
  const [isCompiling, setIsCompiling] = useState(false);
  const [result, setResult] = useState<WebCompileResult | null>(null);
  const [selectedPath, setSelectedPath] = useState<string>("src/program.js");
  const [copied, setCopied] = useState(false);

  const compileProject = useCallback(
    async (withSourceMap: boolean) => {
      setIsCompiling(true);
      try {
        const defaultInputs = stdinText.length > 0 ? stdinText.split(/\r?\n/) : [];
        const res = await fetch("/api/compile/web", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            code,
            sourceFileName: fileName,
            includeSourceMap: withSourceMap,
            defaultInputs,
          }),
        });
        const data = (await res.json()) as WebCompileResult;
        setResult(data);
        if (data.ok && data.files && data.files.length > 0) {
          const exists = data.files.some((f) => f.path === selectedPath);
          if (!exists) {
            setSelectedPath(data.files[0].path);
          }
        }
      } catch (err) {
        setResult({
          ok: false,
          errors: [
            {
              stage: "compiler",
              severity: "error",
              message: err instanceof Error ? err.message : "Failed to reach web compiler endpoint.",
              line: 1,
              column: 1,
            },
          ],
        });
      } finally {
        setIsCompiling(false);
      }
    },
    [code, fileName, selectedPath, stdinText]
  );

  useEffect(() => {
    if (open) {
      void compileProject(includeSourceMap);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const activeFile: WebBuildFile | null = useMemo(() => {
    if (!result?.files || result.files.length === 0) return null;
    return result.files.find((f) => f.path === selectedPath) ?? result.files[0];
  }, [result, selectedPath]);

  const handleDownloadZip = () => {
    if (!result?.ok || !result.files) return;
    const slug = slugifyApp(result.appName || fileName.replace(/\.dpl$/i, ""));
    const blob = createZipBlob(
      result.files.map((f) => ({ path: f.path, content: f.content })),
      `${slug}-web`
    );
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${slug}-web.zip`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleDownloadSingleFile = (file: WebBuildFile) => {
    const blob = new Blob([file.content], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = file.path.split("/").pop() || "file.txt";
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleCopyFile = async (file: WebBuildFile) => {
    try {
      await navigator.clipboard.writeText(file.content);
      setCopied(true);
      setTimeout(() => setCopied(false), 1400);
    } catch {
      // Ignore clipboard permission denial
    }
  };

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-labelledby="web-export-title"
    >
      <div className="flex h-[82vh] w-full max-w-5xl flex-col overflow-hidden rounded-lg border border-[#232D3F] bg-[#0E131B] text-[#E6EDF3] shadow-2xl">
        {/* Header */}
        <div className="flex shrink-0 items-center justify-between gap-4 border-b border-[#1F2735] bg-[#111620] px-5 py-3.5">
          <div className="flex items-center gap-2.5 min-w-0">
            <Globe className="h-4 w-4 shrink-0 text-sky-400" />
            <div className="min-w-0">
              <h2 id="web-export-title" className="text-sm font-semibold truncate">
                Export Web Project (ES2022)
              </h2>
              <p className="text-[11px] font-mono text-[#8B98AC] truncate">
                {fileName} → target: web-es2022
              </p>
            </div>
          </div>

          <div className="flex items-center gap-3 shrink-0">
            <label className="inline-flex items-center gap-1.5 text-xs text-[#C9D3E0] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={includeSourceMap}
                onChange={(e) => {
                  const next = e.target.checked;
                  setIncludeSourceMap(next);
                  void compileProject(next);
                }}
                className="accent-sky-500"
              />
              Source map v3
            </label>

            <button
              type="button"
              onClick={() => void compileProject(includeSourceMap)}
              disabled={isCompiling}
              className="inline-flex items-center gap-1.5 rounded border border-[#263142] bg-[#161D2A] px-2.5 py-1.5 text-xs text-[#C9D3E0] hover:bg-[#1E2738] disabled:opacity-60 cursor-pointer"
            >
              <RotateCw className={`h-3.5 w-3.5 ${isCompiling ? "animate-spin" : ""}`} />
              Rebuild
            </button>

            <button
              type="button"
              onClick={handleDownloadZip}
              disabled={!result?.ok || isCompiling}
              className="inline-flex items-center gap-1.5 rounded bg-sky-500 px-3.5 py-1.5 text-xs font-semibold text-[#07111A] hover:bg-sky-400 disabled:opacity-50 cursor-pointer"
            >
              <Download className="h-3.5 w-3.5" />
              Download .zip
            </button>

            <button
              type="button"
              onClick={onClose}
              aria-label="Close web export dialog"
              className="rounded p-1 text-[#8B98AC] hover:bg-[#1C2434] hover:text-[#E6EDF3] cursor-pointer"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Status strip */}
        <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[#1F2735] bg-[#0B0E14] px-5 py-2 text-[11px] font-mono text-[#8B98AC]">
          <div className="flex items-center gap-2">
            {isCompiling && <span>Compiling verified DPL IR to ES2022 JavaScript...</span>}
            {!isCompiling && result?.ok && (
              <>
                <span className="inline-flex items-center gap-1 text-emerald-400">
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  Ready
                </span>
                <span aria-hidden="true">·</span>
                <span>{result.appName}</span>
                <span aria-hidden="true">·</span>
                <span>{result.irCount} IR instructions</span>
                <span aria-hidden="true">·</span>
                <span>{result.files?.length ?? 0} files</span>
                <span aria-hidden="true">·</span>
                <span>{formatBytes(result.totalBytes ?? 0)}</span>
              </>
            )}
            {!isCompiling && result && !result.ok && (
              <span className="inline-flex items-center gap-1 text-rose-400">
                <AlertCircle className="h-3.5 w-3.5" />
                Compilation blocked ({result.errors.length} error
                {result.errors.length === 1 ? "" : "s"})
              </span>
            )}
          </div>
          <div className="inline-flex items-center gap-1.5 text-[#7A879B]">
            <ShieldCheck className="h-3.5 w-3.5 text-sky-400" />
            <span>Strict CSP · No eval / innerHTML · Never executed on server</span>
          </div>
        </div>

        {/* Body */}
        <div className="flex flex-1 min-h-0 overflow-hidden">
          {!isCompiling && result && !result.ok ? (
            <div className="flex-1 overflow-auto p-6 space-y-3">
              {result.errors.map((err, idx) => (
                <div
                  key={idx}
                  className="rounded-md border border-rose-500/35 bg-rose-500/8 px-4 py-3 text-xs font-mono space-y-1"
                >
                  <div className="flex items-center gap-2 text-rose-300">
                    <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                    <span className="font-semibold capitalize">{err.stage} error</span>
                    <span className="text-rose-400/70">·</span>
                    <span>
                      Line {err.line}, Col {err.column}
                    </span>
                  </div>
                  <p className="text-[#F1F5F9]">{err.message}</p>
                  {err.hint && <p className="text-[11px] text-[#9BA7B8]">Hint: {err.hint}</p>}
                </div>
              ))}
              <div className="rounded-md border border-[#1F2735] bg-[#111620] px-4 py-3 text-xs text-[#9BA7B8] space-y-1">
                <p className="font-medium text-[#E6EDF3]">Supported in web-es2022 exports</p>
                <p>
                  Core DPL v0.1/v0.2 syntax (variables, expressions, loops, functions, closures,
                  recursion, lists, maps, PRINT, INPUT), all 21 built-in functions, and pure
                  standard library modules:{" "}
                  <span className="font-mono text-[#C9D3E0]">
                    {(result.supportedModules ?? ["BOOLEAN", "MATH", "NUMBER", "STRING"]).join(", ")}
                  </span>
                  . Server-only modules (<span className="font-mono">AI</span>,{" "}
                  <span className="font-mono">FILE</span>, <span className="font-mono">HTTP</span>)
                  are excluded from standalone static bundles.
                </p>
              </div>
            </div>
          ) : (
            <>
              {/* File List */}
              <aside className="w-56 shrink-0 border-r border-[#1F2735] bg-[#0B0E14] overflow-y-auto p-2 space-y-0.5">
                {(result?.files ?? []).map((file) => {
                  const active = activeFile?.path === file.path;
                  return (
                    <button
                      key={file.path}
                      type="button"
                      onClick={() => setSelectedPath(file.path)}
                      className={`flex w-full items-center justify-between gap-2 rounded px-2.5 py-1.5 text-left font-mono text-xs transition-colors cursor-pointer ${
                        active
                          ? "bg-[#192231] text-[#E6EDF3]"
                          : "text-[#9BA7B8] hover:bg-[#141B27] hover:text-[#E6EDF3]"
                      }`}
                    >
                      <span className="flex items-center gap-1.5 truncate">
                        <FileCode2 className="h-3.5 w-3.5 shrink-0 text-sky-400/80" />
                        <span className="truncate">{file.path}</span>
                      </span>
                      <span className="shrink-0 text-[10px] text-[#6E7A8E] tabular-nums">
                        {formatBytes(file.bytes)}
                      </span>
                    </button>
                  );
                })}
              </aside>

              {/* File Preview */}
              <div className="flex flex-1 min-w-0 flex-col overflow-hidden bg-[#0B0E14]">
                {activeFile && (
                  <>
                    <div className="flex h-9 shrink-0 items-center justify-between border-b border-[#1F2735] bg-[#111620] px-4 text-xs">
                      <span className="font-mono text-[#C9D3E0] truncate">{activeFile.path}</span>
                      <div className="flex items-center gap-2 shrink-0">
                        <button
                          type="button"
                          onClick={() => void handleCopyFile(activeFile)}
                          className="inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] text-[#9BA7B8] hover:bg-[#1C2434] hover:text-[#E6EDF3] cursor-pointer"
                        >
                          {copied ? (
                            <Check className="h-3 w-3 text-emerald-400" />
                          ) : (
                            <Copy className="h-3 w-3" />
                          )}
                          {copied ? "Copied" : "Copy"}
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDownloadSingleFile(activeFile)}
                          className="inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] text-[#9BA7B8] hover:bg-[#1C2434] hover:text-[#E6EDF3] cursor-pointer"
                        >
                          <Download className="h-3 w-3" />
                          Save file
                        </button>
                      </div>
                    </div>
                    <pre className="flex-1 overflow-auto p-4 font-mono text-[11.5px] leading-5 text-[#D8E1EC] whitespace-pre">
                      {activeFile.content}
                    </pre>
                  </>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
