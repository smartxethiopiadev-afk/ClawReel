import React, { useState } from "react";
import { Copy, Check, Download, FileCode2, FolderArchive } from "lucide-react";
import { GeneratedFile, Language } from "../types";
import { copy } from "../i18n";

interface BundleViewProps {
  lang: Language;
  files: GeneratedFile[];
  onDownloadZip: () => Promise<void>;
  isZipping: boolean;
}

const CATEGORY_LABELS: Record<GeneratedFile["category"], string> = {
  github: "GitHub Actions",
  clawreel: "ClawReel Python",
  colab: "Colab GPU",
  config: "Config & Docs",
};

export const BundleView: React.FC<BundleViewProps> = ({
  lang,
  files,
  onDownloadZip,
  isZipping,
}) => {
  const t = copy(lang).bundle;
  const [selectedPath, setSelectedPath] = useState(
    files[0]?.path || ".github/workflows/clawreel.yml"
  );
  const [copied, setCopied] = useState(false);

  const activeFile = files.find((f) => f.path === selectedPath) || files[0];
  const lines = activeFile ? activeFile.content.split("\n") : [];

  const handleCopy = async () => {
    if (!activeFile) return;
    await navigator.clipboard.writeText(activeFile.content);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  const handleDownloadOne = () => {
    if (!activeFile) return;
    const blob = new Blob([activeFile.content], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = activeFile.name;
    a.click();
    URL.revokeObjectURL(url);
  };

  const grouped = (["github", "clawreel", "colab", "config"] as const)
    .map((cat) => ({
      cat,
      label: CATEGORY_LABELS[cat],
      items: files.filter((f) => f.category === cat),
    }))
    .filter((g) => g.items.length > 0);

  return (
    <div className="space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <p className="text-sm text-slate-600 dark:text-slate-400">
          {t.subtitle}{" "}
          <span className="tabular-nums font-medium">
            ({files.length} {t.filesCount})
          </span>
        </p>
        <button
          type="button"
          onClick={onDownloadZip}
          disabled={isZipping}
          className="inline-flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-semibold bg-amber-500 text-slate-950 hover:bg-amber-400 disabled:opacity-50 whitespace-nowrap shrink-0 cursor-pointer"
        >
          <FolderArchive className="w-4 h-4" />
          {isZipping ? "Packing ZIP..." : copy(lang).downloadZip}
        </button>
      </div>

      {/* Compact Secrets & Workflow Summary Strip */}
      <div className="grid grid-cols-1 md:grid-cols-3 border border-slate-200 dark:border-slate-800 rounded-xl bg-white dark:bg-[#131822] divide-y md:divide-y-0 md:divide-x divide-slate-200 dark:divide-slate-800 text-xs">
        <div className="p-4">
          <div className="font-semibold text-slate-900 dark:text-slate-100">
            {lang === "am" ? "100% Pure Python + .gitignore" : "100% Pure Python + .gitignore"}
          </div>
          <p className="mt-1 text-slate-500 dark:text-slate-400">
            {lang === "am"
              ? "ምንም HTML/UI የለም፤ sample HTML፣ cookies.json እና media ፋይሎች በ .gitignore ተዘግተዋል።"
              : "Zero HTML/UI files exported; sample HTML, cookies.json, and media outputs are gitignored."}
          </p>
        </div>
        <div className="p-4">
          <div className="font-semibold text-slate-900 dark:text-slate-100">
            {lang === "am" ? "Multiple Model Fallback" : "Multiple Model Fallback"}
          </div>
          <p className="mt-1 text-slate-500 dark:text-slate-400">
            {lang === "am"
              ? "Action Run ስትል ብዙ model_names ይጠይቃል — አንዱ እንቢ ሲል በራሱ ወደ ቀጣዩ ይሸጋገራል።"
              : "GitHub Action prompts for comma-separated model_names and rotates automatically on error."}
          </p>
        </div>
        <div className="p-4">
          <div className="font-semibold text-slate-900 dark:text-slate-100">
            {lang === "am" ? "/stop እስክትል ይሠራል" : "Runs Until Telegram /stop"}
          </div>
          <p className="mt-1 text-slate-500 dark:text-slate-400">
            {lang === "am"
              ? "350m timeout እና auto-restart keep-alive አለው፤ የሚቆመው /stop ስትል ብቻ ነው።"
              : "350m window with optional auto-relaunch; exits cleanly only when you send /stop."}
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#131822] overflow-hidden min-h-[600px]">
        <aside className="lg:col-span-4 xl:col-span-3 border-b lg:border-b-0 lg:border-r border-slate-200 dark:border-slate-800 p-4 space-y-5 overflow-y-auto max-h-[340px] lg:max-h-[680px]">
          {grouped.map((group) => (
            <div key={group.cat}>
              <div className="text-xs font-semibold text-slate-500 dark:text-slate-400 mb-2 px-2">
                {group.label}
              </div>
              <div className="space-y-1">
                {group.items.map((f) => {
                  const isActive = f.path === activeFile?.path;
                  return (
                    <button
                      key={f.path}
                      type="button"
                      onClick={() => setSelectedPath(f.path)}
                      className={`w-full text-left flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-xs transition-colors cursor-pointer ${
                        isActive
                          ? "bg-amber-500/15 text-amber-700 dark:text-amber-300 font-medium"
                          : "text-slate-700 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800/70"
                      }`}
                    >
                      <FileCode2 className="w-3.5 h-3.5 shrink-0 opacity-75" />
                      <span className="font-mono truncate">{f.name}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </aside>

        <div className="lg:col-span-8 xl:col-span-9 flex flex-col min-w-0">
          {activeFile && (
            <>
              <div className="px-5 py-3.5 border-b border-slate-200 dark:border-slate-800 flex flex-wrap items-center justify-between gap-3 bg-slate-50 dark:bg-[#0F131C]">
                <div className="min-w-0">
                  <div className="text-xs font-mono font-medium text-slate-900 dark:text-slate-100 truncate">
                    {activeFile.path}
                  </div>
                  <div className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                    {lang === "am" ? activeFile.descriptionAm : activeFile.descriptionEn} ·{" "}
                    <span className="tabular-nums">{lines.length} lines</span>
                  </div>
                </div>

                <div className="flex items-center gap-2 shrink-0">
                  <button
                    type="button"
                    onClick={handleCopy}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium border border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-200 hover:bg-slate-200/70 dark:hover:bg-slate-800 cursor-pointer"
                  >
                    {copied ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                    {copied ? "Copied" : t.copyFile}
                  </button>
                  <button
                    type="button"
                    onClick={handleDownloadOne}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium border border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-200 hover:bg-slate-200/70 dark:hover:bg-slate-800 cursor-pointer"
                  >
                    <Download className="w-3.5 h-3.5" />
                    {t.downloadFile}
                  </button>
                </div>
              </div>

              <div className="flex-1 overflow-auto bg-slate-50 dark:bg-[#0B0E14] max-h-[580px]">
                <table className="w-full text-xs font-mono leading-relaxed border-collapse">
                  <tbody>
                    {lines.map((line, i) => (
                      <tr key={i} className="hover:bg-slate-200/40 dark:hover:bg-slate-800/30">
                        <td className="select-none text-right pr-4 pl-4 py-0 text-slate-400 dark:text-slate-600 tabular-nums align-top w-12">
                          {i + 1}
                        </td>
                        <td className="pr-6 py-0 text-slate-800 dark:text-slate-200 whitespace-pre">
                          {line || " "}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
