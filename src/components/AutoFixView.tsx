import React, { useState } from "react";
import { Wrench, Loader2, AlertCircle, Check, Copy, ArrowRight } from "lucide-react";
import { AutoFixResult, FallbackAttempt, Language, ModelInfo, StudioConfig } from "../types";
import { copy, parseModelQueue, SAMPLE_BPY_ERROR, SAMPLE_BROKEN_BPY } from "../i18n";
import { ModelGate } from "./ModelGate";

interface AutoFixViewProps {
  lang: Language;
  config: StudioConfig;
  onUpdateModelNames: (raw: string) => void;
  availableModels: ModelInfo[];
  onFetchModels: () => Promise<void>;
  isFetchingModels: boolean;
  fetchModelsError: string | null;
  activeBlenderScript: string;
  onApplyFixedScript: (code: string) => void;
}

export const AutoFixView: React.FC<AutoFixViewProps> = ({
  lang,
  config,
  onUpdateModelNames,
  availableModels,
  onFetchModels,
  isFetchingModels,
  fetchModelsError,
  activeBlenderScript,
  onApplyFixedScript,
}) => {
  const t = copy(lang).autofix;
  const queue = parseModelQueue(config.modelNames);
  const [code, setCode] = useState(SAMPLE_BROKEN_BPY);
  const [errorLog, setErrorLog] = useState(SAMPLE_BPY_ERROR);
  const [result, setResult] = useState<AutoFixResult | null>(null);
  const [modelUsed, setModelUsed] = useState("");
  const [attempts, setAttempts] = useState<FallbackAttempt[]>([]);
  const [isFixing, setIsFixing] = useState(false);
  const [fixError, setFixError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const handleRunFix = async () => {
    setFixError(null);
    setIsFixing(true);
    try {
      const res = await fetch("/api/director/autofix", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          modelNames: queue,
          blenderCode: code,
          errorLog,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.error || "Auto-fix failed");
      }
      setModelUsed(data.modelUsed || "");
      setAttempts(data.attempts || []);
      setResult(data.result as AutoFixResult);
    } catch (err) {
      setFixError(err instanceof Error ? err.message : "Auto-fix request failed");
    } finally {
      setIsFixing(false);
    }
  };

  const handleCopy = async () => {
    if (!result?.fixedCode) return;
    await navigator.clipboard.writeText(result.fixedCode);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  return (
    <div className="space-y-6">
      <ModelGate
        lang={lang}
        modelNames={config.modelNames}
        onUpdateModelNames={onUpdateModelNames}
        availableModels={availableModels}
        onFetchModels={onFetchModels}
        isFetching={isFetchingModels}
        fetchError={fetchModelsError}
      />

      <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#131822] p-6 space-y-5">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <p className="text-sm text-slate-600 dark:text-slate-400">{t.subtitle}</p>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => {
                setCode(SAMPLE_BROKEN_BPY);
                setErrorLog(SAMPLE_BPY_ERROR);
                setResult(null);
              }}
              className="px-3 py-1.5 rounded-lg text-xs font-medium border border-slate-300 dark:border-slate-700 cursor-pointer"
            >
              {t.loadSample}
            </button>
            {activeBlenderScript && (
              <button
                type="button"
                onClick={() => setCode(activeBlenderScript)}
                className="px-3 py-1.5 rounded-lg text-xs font-medium border border-slate-300 dark:border-slate-700 cursor-pointer"
              >
                {t.loadActive}
              </button>
            )}
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div>
            <label className="block text-xs font-medium text-slate-600 dark:text-slate-400 mb-1.5">
              {t.codeLabel}
            </label>
            <textarea
              rows={11}
              value={code}
              onChange={(e) => setCode(e.target.value)}
              className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] p-3 text-xs font-mono"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-600 dark:text-slate-400 mb-1.5">
              {t.logLabel}
            </label>
            <textarea
              rows={11}
              value={errorLog}
              onChange={(e) => setErrorLog(e.target.value)}
              className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] p-3 text-xs font-mono text-red-700 dark:text-red-300"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-slate-200 dark:border-slate-800">
          <span className="text-xs text-slate-500 tabular-nums">
            Fallback queue: {queue.length} models · Max retries: {config.maxAutoFixRetries}
          </span>
          <button
            type="button"
            onClick={handleRunFix}
            disabled={isFixing || queue.length === 0 || !code.trim() || !errorLog.trim()}
            className="inline-flex items-center gap-2 px-5 py-2.5 rounded-lg text-sm font-semibold bg-amber-500 text-slate-950 hover:bg-amber-400 disabled:opacity-40 cursor-pointer"
          >
            {isFixing ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                {t.fixing}
              </>
            ) : (
              <>
                <Wrench className="w-4 h-4" />
                {t.runFix}
              </>
            )}
          </button>
        </div>

        {fixError && (
          <div className="flex items-start gap-2 rounded-lg border border-red-300/60 dark:border-red-900/60 bg-red-50 dark:bg-red-950/30 px-3 py-2 text-xs text-red-700 dark:text-red-300">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{fixError}</span>
          </div>
        )}
      </div>

      {result && (
        <section className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#131822] overflow-hidden">
          <div className="p-6 border-b border-slate-200 dark:border-slate-800 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold">
                  {lang === "am" ? "የተገኘው ምክንያት እና ማስተካከያ" : "Diagnosis & Patched Script"}
                </h3>
                {modelUsed && (
                  <p className="text-xs font-mono text-slate-500 mt-0.5">
                    Model used: {modelUsed}
                    {attempts.length > 1 ? ` (${attempts.length} tried)` : ""}
                  </p>
                )}
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={handleCopy}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium border border-slate-300 dark:border-slate-700 cursor-pointer"
                >
                  {copied ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                  {copied ? "Copied" : "Copy"}
                </button>
                {activeBlenderScript && (
                  <button
                    type="button"
                    onClick={() => onApplyFixedScript(result.fixedCode)}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-semibold bg-amber-500 text-slate-950 hover:bg-amber-400 cursor-pointer"
                  >
                    {t.applyToDirector} <ArrowRight className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>
            </div>
            <p className="text-xs text-slate-700 dark:text-slate-300 leading-relaxed">
              <span className="font-semibold">Root cause:</span> {result.rootCause}
            </p>
            <ul className="space-y-1 text-xs text-slate-600 dark:text-slate-400 list-disc pl-5">
              {result.changesMade.map((c, idx) => (
                <li key={idx}>{c}</li>
              ))}
            </ul>
          </div>
          <pre className="p-6 text-xs font-mono leading-relaxed text-slate-800 dark:text-slate-200 bg-slate-50 dark:bg-[#0B0E14] overflow-x-auto max-h-[420px]">
            {result.fixedCode}
          </pre>
        </section>
      )}
    </div>
  );
};
