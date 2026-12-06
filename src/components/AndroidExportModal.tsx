import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Copy,
  Download,
  FileCode2,
  RotateCw,
  ShieldCheck,
  Smartphone,
  X,
} from "lucide-react";
import type {
  AndroidCompileResult,
  AndroidPermissionKey,
  WebBuildFile,
} from "../types/dpl";
import { createZipBlob } from "../utils/zip";

interface AndroidExportModalProps {
  open: boolean;
  onClose: () => void;
  code: string;
  fileName: string;
  stdinText: string;
}

const PERMISSION_OPTIONS: Array<{ key: AndroidPermissionKey; label: string; note: string }> = [
  { key: "internet", label: "Internet", note: "HTTPS only" },
  { key: "camera", label: "Camera", note: "Runtime prompt" },
  { key: "location", label: "GPS / Location", note: "Runtime prompt" },
  { key: "bluetooth", label: "Bluetooth", note: "API 31+ runtime" },
];

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  return `${(bytes / 1024).toFixed(1)} KB`;
}

function defaultPackageId(fileName: string): string {
  const base = fileName
    .replace(/\.dpl$/i, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "");
  const seg = base && /^[a-z]/.test(base) ? base.slice(0, 32) : `app${base.slice(0, 28) || "main"}`;
  return `com.dolphin.${seg}`;
}

function slugifyApp(name: string): string {
  const cleaned = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return cleaned || "dolphin-android-app";
}

export const AndroidExportModal: React.FC<AndroidExportModalProps> = ({
  open,
  onClose,
  code,
  fileName,
  stdinText,
}) => {
  const [packageId, setPackageId] = useState(() => defaultPackageId(fileName));
  const [permissions, setPermissions] = useState<AndroidPermissionKey[]>([]);
  const [includeFirebase, setIncludeFirebase] = useState(false);
  const [minSdk, setMinSdk] = useState(24);
  const [versionName, setVersionName] = useState("1.0.0");

  const [isCompiling, setIsCompiling] = useState(false);
  const [result, setResult] = useState<AndroidCompileResult | null>(null);
  const [selectedPath, setSelectedPath] = useState("app/src/main/AndroidManifest.xml");
  const [copied, setCopied] = useState(false);

  const compileProject = useCallback(
    async (opts?: {
      pkg?: string;
      perms?: AndroidPermissionKey[];
      firebase?: boolean;
      sdk?: number;
      ver?: string;
    }) => {
      setIsCompiling(true);
      try {
        const defaultInputs = stdinText.length > 0 ? stdinText.split(/\r?\n/) : [];
        const res = await fetch("/api/compile/android", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            code,
            sourceFileName: fileName,
            packageId: opts?.pkg ?? packageId,
            permissions: opts?.perms ?? permissions,
            includeFirebase: opts?.firebase ?? includeFirebase,
            minSdk: opts?.sdk ?? minSdk,
            targetSdk: 35,
            versionName: opts?.ver ?? versionName,
            versionCode: 1,
            defaultInputs,
          }),
        });
        const data = (await res.json()) as AndroidCompileResult;
        setResult(data);
        if (data.ok && data.files && data.files.length > 0) {
          const exists = data.files.some((f) => f.path === selectedPath);
          if (!exists) {
            const manifest = data.files.find((f) => f.path.endsWith("AndroidManifest.xml"));
            setSelectedPath(manifest ? manifest.path : data.files[0].path);
          }
        }
      } catch (err) {
        setResult({
          ok: false,
          errors: [
            {
              stage: "compiler",
              severity: "error",
              message:
                err instanceof Error ? err.message : "Failed to reach Android compiler endpoint.",
              line: 1,
              column: 1,
            },
          ],
        });
      } finally {
        setIsCompiling(false);
      }
    },
    [code, fileName, includeFirebase, minSdk, packageId, permissions, selectedPath, stdinText, versionName]
  );

  useEffect(() => {
    if (open) {
      const nextPkg = defaultPackageId(fileName);
      setPackageId(nextPkg);
      void compileProject({ pkg: nextPkg });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, fileName]);

  const togglePermission = (key: AndroidPermissionKey) => {
    const next = permissions.includes(key)
      ? permissions.filter((p) => p !== key)
      : [...permissions, key];
    setPermissions(next);
    void compileProject({ perms: next });
  };

  const activeFile: WebBuildFile | null = useMemo(() => {
    if (!result?.files || result.files.length === 0) return null;
    return result.files.find((f) => f.path === selectedPath) ?? result.files[0];
  }, [result, selectedPath]);

  const handleDownloadZip = () => {
    if (!result?.ok || !result.files) return;
    const slug = slugifyApp(result.appName || fileName.replace(/\.dpl$/i, ""));
    const blob = createZipBlob(
      result.files.map((f) => ({ path: f.path, content: f.content })),
      `${slug}-android`
    );
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${slug}-android.zip`;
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
      // Ignore clipboard denial
    }
  };

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-labelledby="android-export-title"
    >
      <div className="flex h-[86vh] w-full max-w-6xl flex-col overflow-hidden rounded-lg border border-[#232D3F] bg-[#0E131B] text-[#E6EDF3] shadow-2xl">
        {/* Header */}
        <div className="flex shrink-0 items-center justify-between gap-4 border-b border-[#1F2735] bg-[#111620] px-5 py-3.5">
          <div className="flex items-center gap-2.5 min-w-0">
            <Smartphone className="h-4 w-4 shrink-0 text-emerald-400" />
            <div className="min-w-0">
              <h2 id="android-export-title" className="text-sm font-semibold truncate">
                Export Android Studio Project (Kotlin + Jetpack Compose)
              </h2>
              <p className="text-[11px] font-mono text-[#8B98AC] truncate">
                {fileName} → target: android-kotlin · Source &amp; Gradle files only (no prebuilt APK/AAB)
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2.5 shrink-0">
            <button
              type="button"
              onClick={() => void compileProject()}
              disabled={isCompiling}
              className="inline-flex items-center gap-1.5 rounded border border-[#263142] bg-[#161D2A] px-2.5 py-1.5 text-xs text-[#C9D3E0] hover:bg-[#1E2738] disabled:opacity-60 cursor-pointer"
            >
              <RotateCw className={`h-3.5 w-3.5 ${isCompiling ? "animate-spin" : ""}`} />
              Generate
            </button>

            <button
              type="button"
              onClick={handleDownloadZip}
              disabled={!result?.ok || isCompiling}
              className="inline-flex items-center gap-1.5 rounded bg-emerald-500 px-3.5 py-1.5 text-xs font-semibold text-[#06150E] hover:bg-emerald-400 disabled:opacity-50 cursor-pointer"
            >
              <Download className="h-3.5 w-3.5" />
              Download .zip
            </button>

            <button
              type="button"
              onClick={onClose}
              aria-label="Close Android export dialog"
              className="rounded p-1 text-[#8B98AC] hover:bg-[#1C2434] hover:text-[#E6EDF3] cursor-pointer"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Configuration Bar */}
        <div className="flex shrink-0 flex-wrap items-end gap-4 border-b border-[#1F2735] bg-[#0C1119] px-5 py-3 text-xs">
          <div className="flex flex-col gap-1">
            <label htmlFor="android-pkg-id" className="text-[11px] text-[#8B98AC]">
              Package ID
            </label>
            <input
              id="android-pkg-id"
              type="text"
              value={packageId}
              onChange={(e) => setPackageId(e.target.value)}
              onBlur={() => void compileProject()}
              placeholder="com.dolphin.myapp"
              className="w-56 rounded border border-[#263142] bg-[#0B0E14] px-2.5 py-1 font-mono text-xs text-[#E6EDF3] outline-none focus:border-emerald-500"
            />
          </div>

          <div className="flex flex-col gap-1">
            <label htmlFor="android-min-sdk" className="text-[11px] text-[#8B98AC]">
              minSdk
            </label>
            <select
              id="android-min-sdk"
              value={minSdk}
              onChange={(e) => {
                const v = Number(e.target.value);
                setMinSdk(v);
                void compileProject({ sdk: v });
              }}
              className="rounded border border-[#263142] bg-[#0B0E14] px-2 py-1 font-mono text-xs text-[#E6EDF3] outline-none focus:border-emerald-500"
            >
              <option value={24}>24 (Android 7.0)</option>
              <option value={26}>26 (Android 8.0)</option>
              <option value={29}>29 (Android 10)</option>
              <option value={31}>31 (Android 12)</option>
            </select>
          </div>

          <div className="flex flex-col gap-1">
            <label htmlFor="android-ver-name" className="text-[11px] text-[#8B98AC]">
              Version
            </label>
            <input
              id="android-ver-name"
              type="text"
              value={versionName}
              onChange={(e) => setVersionName(e.target.value)}
              onBlur={() => void compileProject()}
              className="w-20 rounded border border-[#263142] bg-[#0B0E14] px-2 py-1 font-mono text-xs text-[#E6EDF3] outline-none focus:border-emerald-500"
            />
          </div>

          <div className="flex flex-col gap-1">
            <span className="text-[11px] text-[#8B98AC]">Explicit Permissions</span>
            <div className="flex flex-wrap items-center gap-3 py-0.5">
              {PERMISSION_OPTIONS.map((opt) => (
                <label
                  key={opt.key}
                  title={opt.note}
                  className="inline-flex items-center gap-1.5 text-xs text-[#C9D3E0] cursor-pointer select-none"
                >
                  <input
                    type="checkbox"
                    checked={permissions.includes(opt.key)}
                    onChange={() => togglePermission(opt.key)}
                    className="accent-emerald-500"
                  />
                  {opt.label}
                </label>
              ))}
              <label
                title="Adds google-services.json.template (gitignored) and FirebaseConfig.kt"
                className="inline-flex items-center gap-1.5 border-l border-[#263142] pl-3 text-xs text-[#C9D3E0] cursor-pointer select-none"
              >
                <input
                  type="checkbox"
                  checked={includeFirebase}
                  onChange={(e) => {
                    const next = e.target.checked;
                    setIncludeFirebase(next);
                    void compileProject({ firebase: next });
                  }}
                  className="accent-emerald-500"
                />
                Firebase template
              </label>
            </div>
          </div>
        </div>

        {/* Status strip */}
        <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[#1F2735] bg-[#0B0E14] px-5 py-2 text-[11px] font-mono text-[#8B98AC]">
          <div className="flex items-center gap-2">
            {isCompiling && <span>Generating Kotlin &amp; Jetpack Compose project...</span>}
            {!isCompiling && result?.ok && (
              <>
                <span className="inline-flex items-center gap-1 text-emerald-400">
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  Ready
                </span>
                <span aria-hidden="true">·</span>
                <span>{result.appName}</span>
                <span aria-hidden="true">·</span>
                <span>{result.packageId}</span>
                <span aria-hidden="true">·</span>
                <span>{result.files?.length ?? 0} files</span>
                <span aria-hidden="true">·</span>
                <span>{formatBytes(result.totalBytes ?? 0)}</span>
              </>
            )}
            {!isCompiling && result && !result.ok && (
              <span className="inline-flex items-center gap-1 text-rose-400">
                <AlertCircle className="h-3.5 w-3.5" />
                Generation blocked ({result.errors.length} error
                {result.errors.length === 1 ? "" : "s"})
              </span>
            )}
          </div>
          <div className="inline-flex items-center gap-1.5 text-[#7A879B]">
            <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
            <span>allowBackup=false · HTTPS only · Explicit runtime permissions</span>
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
            </div>
          ) : (
            <>
              <aside className="w-72 shrink-0 border-r border-[#1F2735] bg-[#0B0E14] overflow-y-auto p-2 space-y-0.5">
                {(result?.files ?? []).map((file) => {
                  const active = activeFile?.path === file.path;
                  return (
                    <button
                      key={file.path}
                      type="button"
                      onClick={() => setSelectedPath(file.path)}
                      title={file.path}
                      className={`flex w-full items-center justify-between gap-2 rounded px-2 py-1.5 text-left font-mono text-[11px] transition-colors cursor-pointer ${
                        active
                          ? "bg-[#192231] text-[#E6EDF3]"
                          : "text-[#9BA7B8] hover:bg-[#141B27] hover:text-[#E6EDF3]"
                      }`}
                    >
                      <span className="flex items-center gap-1.5 truncate">
                        <FileCode2 className="h-3.5 w-3.5 shrink-0 text-emerald-400/80" />
                        <span className="truncate">{file.path}</span>
                      </span>
                      <span className="shrink-0 text-[10px] text-[#6E7A8E] tabular-nums">
                        {formatBytes(file.bytes)}
                      </span>
                    </button>
                  );
                })}
              </aside>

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
