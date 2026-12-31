import React, { useEffect, useState } from "react";
import { RefreshCw, Plus, X, Search, ChevronDown, ChevronUp, AlertCircle } from "lucide-react";
import { Language, ModelInfo } from "../types";
import { copy, parseModelQueue } from "../i18n";

interface ModelGateProps {
  lang: Language;
  modelNames: string;
  onUpdateModelNames: (raw: string) => void;
  availableModels: ModelInfo[];
  onFetchModels: () => Promise<void>;
  isFetching: boolean;
  fetchError: string | null;
}

export const ModelGate: React.FC<ModelGateProps> = ({
  lang,
  modelNames,
  onUpdateModelNames,
  availableModels,
  onFetchModels,
  isFetching,
  fetchError,
}) => {
  const t = copy(lang).modelGate;
  const [manualInput, setManualInput] = useState(modelNames);
  const [showList, setShowList] = useState(false);
  const [search, setSearch] = useState("");

  useEffect(() => {
    setManualInput(modelNames);
  }, [modelNames]);

  const queue = parseModelQueue(modelNames);

  const filtered = availableModels.filter((m) => {
    const q = search.trim().toLowerCase();
    if (!q) return true;
    return m.id.toLowerCase().includes(q) || m.displayName.toLowerCase().includes(q);
  });

  const handleSave = (e: React.FormEvent) => {
    e.preventDefault();
    const parsed = parseModelQueue(manualInput);
    onUpdateModelNames(parsed.join(", "));
  };

  const handleToggleModel = (id: string) => {
    const exists = queue.includes(id);
    const next = exists ? queue.filter((m) => m !== id) : [...queue, id];
    onUpdateModelNames(next.join(", "));
  };

  const handleRemove = (id: string) => {
    onUpdateModelNames(queue.filter((m) => m !== id).join(", "));
  };

  const handleFetchClick = async () => {
    await onFetchModels();
    setShowList(true);
  };

  return (
    <section className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#131822] p-5">
      <div className="flex flex-col lg:flex-row lg:items-start lg:justify-between gap-4">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
              {t.heading}
            </h2>
            <span className="text-slate-400 dark:text-slate-600" aria-hidden="true">
              ·
            </span>
            <span className="text-xs text-slate-500 dark:text-slate-400 tabular-nums">
              {queue.length} {lang === "am" ? "ሞዴሎች" : "models"}
            </span>
          </div>
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400 max-w-2xl">
            {t.desc}
          </p>

          {queue.length > 0 && (
            <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs">
              {queue.map((id, idx) => (
                <span
                  key={id}
                  className="inline-flex items-center gap-1.5 font-mono text-slate-800 dark:text-slate-200"
                >
                  <span className="text-amber-600 dark:text-amber-400 tabular-nums">
                    {idx + 1}.
                  </span>
                  <span>{id}</span>
                  <button
                    type="button"
                    onClick={() => handleRemove(id)}
                    aria-label={`Remove ${id}`}
                    className="text-slate-400 hover:text-red-500 cursor-pointer"
                  >
                    <X className="w-3 h-3" />
                  </button>
                </span>
              ))}
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <form onSubmit={handleSave} className="flex items-center gap-2">
            <input
              type="text"
              value={manualInput}
              onChange={(e) => setManualInput(e.target.value)}
              placeholder={t.inputPlaceholder}
              className="w-60 sm:w-72 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] px-3 py-2 text-xs font-mono text-slate-900 dark:text-slate-100 placeholder:text-slate-400 dark:placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-amber-500/50"
            />
            <button
              type="submit"
              className="px-3.5 py-2 rounded-lg text-xs font-semibold bg-amber-500 text-slate-950 hover:bg-amber-400 transition-colors whitespace-nowrap shrink-0 cursor-pointer"
            >
              {t.setBtn}
            </button>
          </form>

          <button
            type="button"
            onClick={handleFetchClick}
            disabled={isFetching}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-medium border border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50 transition-colors whitespace-nowrap shrink-0 cursor-pointer"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isFetching ? "animate-spin" : ""}`} />
            {isFetching ? t.fetching : t.fetchBtn}
          </button>

          {availableModels.length > 0 && (
            <button
              type="button"
              onClick={() => setShowList((v) => !v)}
              aria-label="Toggle model list"
              className="inline-flex items-center justify-center p-2 rounded-lg border border-slate-300 dark:border-slate-700 text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 transition-colors cursor-pointer"
            >
              {showList ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
            </button>
          )}
        </div>
      </div>

      {fetchError && (
        <div className="mt-3 flex items-start gap-2 rounded-lg border border-red-300/60 dark:border-red-900/60 bg-red-50 dark:bg-red-950/30 px-3 py-2 text-xs text-red-700 dark:text-red-300">
          <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
          <span>{fetchError}</span>
        </div>
      )}

      {showList && availableModels.length > 0 && (
        <div className="mt-4 pt-4 border-t border-slate-200 dark:border-slate-800">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 mb-3">
            <span className="text-xs text-slate-500 dark:text-slate-400 tabular-nums">
              {filtered.length} / {availableModels.length}{" "}
              {lang === "am" ? "API ሞዴሎች (በጠቅታ ወደ Queue ይጨምሩ)" : "live API models (click to add/remove)"}
            </span>
            <div className="relative">
              <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400" />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder={lang === "am" ? "ሞዴል ፈልግ..." : "Filter models..."}
                className="w-full sm:w-56 pl-8 pr-3 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] text-xs text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-amber-500/40"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2 max-h-60 overflow-y-auto pr-1">
            {filtered.map((m) => {
              const idx = queue.indexOf(m.id);
              const selected = idx >= 0;
              return (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => handleToggleModel(m.id)}
                  className={`text-left px-3 py-2.5 rounded-lg border transition-colors cursor-pointer ${
                    selected
                      ? "border-amber-500 bg-amber-500/10"
                      : "border-slate-200 dark:border-slate-800 hover:border-slate-400 dark:hover:border-slate-600 bg-slate-50/70 dark:bg-[#0B0E14]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-mono font-medium text-slate-900 dark:text-slate-100 truncate">
                      {m.id}
                    </span>
                    {selected ? (
                      <span className="text-[11px] font-mono text-amber-600 dark:text-amber-400 tabular-nums shrink-0">
                        #{idx + 1}
                      </span>
                    ) : (
                      <Plus className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                    )}
                  </div>
                  <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400 truncate">
                    {m.displayName}
                  </p>
                </button>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
};
