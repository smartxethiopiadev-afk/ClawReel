import React, { useState } from "react";
import {
  Play,
  Copy,
  Check,
  Download,
  AlertCircle,
  Loader2,
  Trash2,
  ArrowRight,
  Film,
} from "lucide-react";
import {
  DirectorResponse,
  Language,
  ModelInfo,
  SavedProject,
  StudioConfig,
} from "../types";
import { copy, parseModelQueue, SAMPLE_TOPIC } from "../i18n";
import { ModelGate } from "./ModelGate";

const PREVIEW_IMAGE = "/src/assets/images/blender_solar_preview_1798755290767.jpg";

interface DirectorViewProps {
  lang: Language;
  config: StudioConfig;
  onUpdateConfig: (patch: Partial<StudioConfig>) => void;
  availableModels: ModelInfo[];
  onFetchModels: () => Promise<void>;
  isFetchingModels: boolean;
  fetchModelsError: string | null;
  topic: string;
  onTopicChange: (v: string) => void;
  activeResponse: DirectorResponse | null;
  onGenerate: () => Promise<void>;
  isGenerating: boolean;
  generateError: string | null;
  savedProjects: SavedProject[];
  onLoadProject: (p: SavedProject) => void;
  onDeleteProject: (id: string) => void;
  onJumpToBundle: () => void;
  onJumpToTelegram: () => void;
}

export const DirectorView: React.FC<DirectorViewProps> = ({
  lang,
  config,
  onUpdateConfig,
  availableModels,
  onFetchModels,
  isFetchingModels,
  fetchModelsError,
  topic,
  onTopicChange,
  activeResponse,
  onGenerate,
  isGenerating,
  generateError,
  savedProjects,
  onLoadProject,
  onDeleteProject,
  onJumpToBundle,
  onJumpToTelegram,
}) => {
  const t = copy(lang).director;
  const [outputTab, setOutputTab] = useState<"script" | "blender" | "edit">("script");
  const [copiedCode, setCopiedCode] = useState(false);
  const [imgFailed, setImgFailed] = useState(false);

  const queue = parseModelQueue(config.modelNames);
  const resolutionLabel = config.aspectRatio === "9:16" ? "1080×1920" : "1920×1080";
  const totalFrames = config.durationSeconds * config.fps;

  const handleCopyCode = async () => {
    if (!activeResponse?.plan.blenderScript) return;
    await navigator.clipboard.writeText(activeResponse.plan.blenderScript);
    setCopiedCode(true);
    setTimeout(() => setCopiedCode(false), 1800);
  };

  const handleDownloadPy = () => {
    if (!activeResponse?.plan.blenderScript) return;
    const blob = new Blob([activeResponse.plan.blenderScript], { type: "text/x-python" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "scene.py";
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-6">
      <ModelGate
        lang={lang}
        modelNames={config.modelNames}
        onUpdateModelNames={(raw) => onUpdateConfig({ modelNames: raw })}
        availableModels={availableModels}
        onFetchModels={onFetchModels}
        isFetching={isFetchingModels}
        fetchError={fetchModelsError}
      />

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-stretch">
        <div className="lg:col-span-7 flex flex-col justify-between rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#131822] p-6">
          <div className="space-y-4">
            <div className="flex items-center justify-between gap-3">
              <label
                htmlFor="director-topic"
                className="text-sm font-semibold text-slate-900 dark:text-slate-100"
              >
                {t.topicLabel}
              </label>
              <button
                type="button"
                onClick={() => onTopicChange(SAMPLE_TOPIC)}
                className="text-xs font-medium text-amber-600 dark:text-amber-400 hover:underline whitespace-nowrap shrink-0 cursor-pointer"
              >
                {lang === "am" ? "ናሙና ርዕስ" : "Use sample"}
              </button>
            </div>

            <textarea
              id="director-topic"
              rows={3}
              value={topic}
              onChange={(e) => onTopicChange(e.target.value)}
              placeholder={t.topicPlaceholder}
              className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] px-3.5 py-3 text-sm text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-amber-500/50 resize-none"
            />

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 pt-1">
              <div>
                <span className="block text-xs text-slate-500 dark:text-slate-400 mb-1">
                  Aspect Ratio
                </span>
                <div className="flex rounded-lg border border-slate-300 dark:border-slate-700 p-0.5 bg-slate-100 dark:bg-[#0B0E14]">
                  {(["9:16", "16:9"] as const).map((ratio) => (
                    <button
                      key={ratio}
                      type="button"
                      onClick={() => onUpdateConfig({ aspectRatio: ratio })}
                      className={`flex-1 py-1.5 text-xs font-medium rounded-md transition-colors cursor-pointer ${
                        config.aspectRatio === ratio
                          ? "bg-white dark:bg-slate-800 text-slate-900 dark:text-white shadow-sm"
                          : "text-slate-500 dark:text-slate-400"
                      }`}
                    >
                      {ratio}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <span className="block text-xs text-slate-500 dark:text-slate-400 mb-1">
                  Render Engine
                </span>
                <div className="flex rounded-lg border border-slate-300 dark:border-slate-700 p-0.5 bg-slate-100 dark:bg-[#0B0E14]">
                  {(["EEVEE", "CYCLES"] as const).map((eng) => (
                    <button
                      key={eng}
                      type="button"
                      onClick={() => onUpdateConfig({ renderEngine: eng })}
                      className={`flex-1 py-1.5 text-xs font-medium rounded-md transition-colors cursor-pointer ${
                        config.renderEngine === eng
                          ? "bg-white dark:bg-slate-800 text-slate-900 dark:text-white shadow-sm"
                          : "text-slate-500 dark:text-slate-400"
                      }`}
                    >
                      {eng === "EEVEE" ? "EEVEE" : "Cycles"}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <label className="block text-xs text-slate-500 dark:text-slate-400 mb-1">
                  Duration (sec)
                </label>
                <input
                  type="number"
                  min={15}
                  max={300}
                  step={5}
                  value={config.durationSeconds}
                  onChange={(e) =>
                    onUpdateConfig({ durationSeconds: Math.max(15, Number(e.target.value) || 45) })
                  }
                  className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] px-3 py-1.5 text-xs font-mono tabular-nums text-slate-900 dark:text-slate-100"
                />
              </div>

              <div>
                <label className="block text-xs text-slate-500 dark:text-slate-400 mb-1">
                  Narration
                </label>
                <select
                  value={config.narrationLanguage}
                  onChange={(e) =>
                    onUpdateConfig({ narrationLanguage: e.target.value as "Amharic" | "English" })
                  }
                  className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] px-2.5 py-1.5 text-xs text-slate-900 dark:text-slate-100"
                >
                  <option value="Amharic">Amharic (አማርኛ)</option>
                  <option value="English">English</option>
                </select>
              </div>
            </div>
          </div>

          <div className="mt-5 pt-4 border-t border-slate-200 dark:border-slate-800 flex flex-wrap items-center justify-between gap-3">
            <div className="text-xs text-slate-500 dark:text-slate-400 tabular-nums">
              {resolutionLabel} · {config.fps} fps · {totalFrames} frames
            </div>

            <button
              type="button"
              onClick={onGenerate}
              disabled={isGenerating || !topic.trim() || queue.length === 0}
              className="inline-flex items-center gap-2 px-5 py-2.5 rounded-lg text-sm font-semibold bg-amber-500 text-slate-950 hover:bg-amber-400 disabled:opacity-40 disabled:cursor-not-allowed transition-colors whitespace-nowrap shrink-0 cursor-pointer"
            >
              {isGenerating ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" />
                  {t.generating}
                </>
              ) : (
                <>
                  <Play className="w-4 h-4 fill-current" />
                  {t.generateBtn}
                </>
              )}
            </button>
          </div>

          {queue.length === 0 && (
            <p className="mt-2.5 text-xs text-amber-600 dark:text-amber-400">
              {lang === "am"
                ? "ከላይ አንድ ወይም ከዚያ በላይ Model IDs ያስገቡ።"
                : "Add one or more Model IDs to the fallback queue above before generating."}
            </p>
          )}

          {generateError && (
            <div className="mt-3 flex items-start gap-2 rounded-lg border border-red-300/60 dark:border-red-900/60 bg-red-50 dark:bg-red-950/30 px-3 py-2 text-xs text-red-700 dark:text-red-300">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{generateError}</span>
            </div>
          )}
        </div>

        <div className="lg:col-span-5 relative overflow-hidden rounded-xl border border-slate-200 dark:border-slate-800 bg-[#0B0E14] min-h-[260px]">
          {!imgFailed ? (
            <img
              src={PREVIEW_IMAGE}
              alt="3D Blender EEVEE solar system render preview"
              referrerPolicy="no-referrer"
              onError={() => setImgFailed(true)}
              className="w-full h-full object-cover"
            />
          ) : (
            <div className="w-full h-full flex flex-col items-center justify-center bg-slate-900 text-slate-400 p-6">
              <Film className="w-10 h-10 mb-2 text-amber-500/70" />
              <span className="text-xs">Blender 3D Target Preview</span>
            </div>
          )}
          <div className="absolute inset-0 bg-gradient-to-t from-black/85 via-black/35 to-transparent" />
          <div className="absolute bottom-0 left-0 right-0 p-5 text-white">
            <p className="text-xs text-slate-300 tabular-nums">
              ClawReel · T4 15GB VRAM · {config.renderEngine}
            </p>
            <h3 className="mt-1 font-display text-lg font-semibold leading-snug text-balance">
              {activeResponse?.plan.title || "Blender 4.2 + Whisper + FFmpeg NVENC"}
            </h3>
            <p className="mt-1 text-xs text-slate-300">
              {config.aspectRatio} · {config.bridgeMode} · {queue.length} fallback models
            </p>
          </div>
        </div>
      </div>

      {activeResponse && (
        <section className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#131822] overflow-hidden">
          <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 px-6 py-4 border-b border-slate-200 dark:border-slate-800">
            <div>
              <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                {activeResponse.plan.title}
              </h3>
              <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400 tabular-nums">
                Model used: <span className="font-mono">{activeResponse.modelUsed}</span> ·{" "}
                {activeResponse.plan.scenes.length} scenes · Est.{" "}
                {activeResponse.plan.estimatedRenderMinutes} min
              </p>
            </div>

            <div className="flex items-center gap-1 p-1 rounded-lg bg-slate-100 dark:bg-[#0B0E14]">
              {(
                [
                  { id: "script", label: t.tabScript },
                  { id: "blender", label: t.tabBlender },
                  { id: "edit", label: t.tabEdit },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setOutputTab(tab.id)}
                  className={`px-3 py-1.5 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 cursor-pointer ${
                    outputTab === tab.id
                      ? "bg-white dark:bg-slate-800 text-slate-900 dark:text-white shadow-sm"
                      : "text-slate-600 dark:text-slate-400"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>

          {activeResponse.attempts && activeResponse.attempts.length > 1 && (
            <div className="px-6 py-2.5 border-b border-slate-200 dark:border-slate-800 text-xs text-slate-600 dark:text-slate-400 flex flex-wrap gap-x-4 gap-y-1">
              {activeResponse.attempts.map((a, idx) => (
                <span key={idx} className="font-mono">
                  {a.model}: {a.ok ? "OK" : `failed (${a.error?.slice(0, 48) || "error"})`}
                </span>
              ))}
            </div>
          )}

          <div className="px-6 py-3 bg-amber-500/10 border-b border-amber-500/20 flex flex-wrap items-center justify-between gap-2 text-xs text-amber-800 dark:text-amber-300">
            <span>{t.readyBanner}</span>
            <div className="flex items-center gap-4">
              <button
                type="button"
                onClick={onJumpToTelegram}
                className="inline-flex items-center gap-1 font-semibold hover:underline cursor-pointer"
              >
                Telegram Control <ArrowRight className="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                onClick={onJumpToBundle}
                className="inline-flex items-center gap-1 font-semibold hover:underline cursor-pointer"
              >
                GitHub Repo Files <ArrowRight className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          {outputTab === "script" && (
            <div className="p-6 overflow-x-auto">
              <p className="text-sm text-slate-700 dark:text-slate-300 mb-4">
                <span className="font-semibold text-slate-900 dark:text-slate-100">Hook:</span>{" "}
                {activeResponse.plan.hook}
              </p>
              <table className="w-full text-left text-xs border-collapse">
                <thead>
                  <tr className="border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400">
                    <th className="py-2 pr-4 font-medium">Scene</th>
                    <th className="py-2 pr-4 font-medium">Timing</th>
                    <th className="py-2 pr-4 font-medium">Narration</th>
                    <th className="py-2 pr-4 font-medium">3D Direction</th>
                    <th className="py-2 font-medium">Caption</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {activeResponse.plan.scenes.map((scene) => (
                    <tr key={scene.sceneNumber} className="align-top">
                      <td className="py-3 pr-4 font-medium text-slate-900 dark:text-slate-100 whitespace-nowrap">
                        {scene.sceneNumber}. {scene.title}
                      </td>
                      <td className="py-3 pr-4 font-mono tabular-nums text-slate-500 whitespace-nowrap">
                        {scene.startSec}s–{scene.endSec}s
                      </td>
                      <td className="py-3 pr-4 text-slate-700 dark:text-slate-300 max-w-xs">
                        {scene.narration}
                      </td>
                      <td className="py-3 pr-4 text-slate-600 dark:text-slate-400 max-w-xs">
                        {scene.visualDirection}
                      </td>
                      <td className="py-3 text-slate-700 dark:text-slate-300">
                        {scene.captionOverlay}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {outputTab === "blender" && (
            <div>
              <div className="flex items-center justify-between px-6 py-3 border-b border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-[#0B0E14]">
                <span className="text-xs font-mono text-slate-500">colab/generated_scene.py</span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={handleCopyCode}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium border border-slate-300 dark:border-slate-700 cursor-pointer"
                  >
                    {copiedCode ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                    {copiedCode ? t.copied : t.copyCode}
                  </button>
                  <button
                    type="button"
                    onClick={handleDownloadPy}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium border border-slate-300 dark:border-slate-700 cursor-pointer"
                  >
                    <Download className="w-3.5 h-3.5" />
                    {t.downloadPy}
                  </button>
                </div>
              </div>
              <pre className="p-6 text-xs font-mono leading-relaxed text-slate-800 dark:text-slate-200 bg-slate-50 dark:bg-[#0B0E14] overflow-x-auto max-h-[460px]">
                {activeResponse.plan.blenderScript}
              </pre>
            </div>
          )}

          {outputTab === "edit" && (
            <div className="p-6 grid grid-cols-1 md:grid-cols-2 gap-6 text-xs">
              <div className="space-y-2.5">
                <div className="flex justify-between py-2 border-b border-slate-200 dark:border-slate-800">
                  <span className="text-slate-500">Resolution</span>
                  <span className="font-mono tabular-nums">
                    {activeResponse.plan.editPlan.aspectRatio} ·{" "}
                    {activeResponse.plan.editPlan.resolution}
                  </span>
                </div>
                <div className="flex justify-between py-2 border-b border-slate-200 dark:border-slate-800">
                  <span className="text-slate-500">Estimated Size</span>
                  <span className="font-mono tabular-nums">
                    {activeResponse.plan.editPlan.estimatedFileSizeMb} MB
                  </span>
                </div>
                <div className="flex justify-between py-2 border-b border-slate-200 dark:border-slate-800">
                  <span className="text-slate-500">Delivery</span>
                  <span>{activeResponse.plan.editPlan.deliveryChannel}</span>
                </div>
              </div>
              <div>
                <div className="text-slate-500 mb-1">FFmpeg NVENC Command Hint</div>
                <pre className="p-3 rounded-lg bg-slate-100 dark:bg-[#0B0E14] font-mono overflow-x-auto">
                  {activeResponse.plan.editPlan.ffmpegCommandHint}
                </pre>
              </div>
            </div>
          )}
        </section>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <section className="lg:col-span-7 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#131822] p-6">
          <h3 className="text-sm font-semibold mb-4">{t.historyTitle}</h3>
          {savedProjects.length === 0 ? (
            <p className="text-xs text-slate-500 py-5 text-center">{t.emptyHistory}</p>
          ) : (
            <div className="divide-y divide-slate-200 dark:divide-slate-800">
              {savedProjects.map((p) => (
                <div key={p.id} className="py-3 flex items-center justify-between gap-4">
                  <button
                    type="button"
                    onClick={() => onLoadProject(p)}
                    className="text-left min-w-0 flex-1 cursor-pointer"
                  >
                    <div className="text-sm font-medium truncate">{p.response.plan.title}</div>
                    <div className="text-xs text-slate-500 tabular-nums">
                      {p.aspectRatio} · {p.renderEngine} · <span className="font-mono">{p.modelUsed}</span>
                    </div>
                  </button>
                  <button
                    type="button"
                    onClick={() => onDeleteProject(p.id)}
                    aria-label="Delete saved project"
                    className="p-2 text-slate-400 hover:text-red-500 cursor-pointer"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="lg:col-span-5 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#131822] p-6">
          <h3 className="text-sm font-semibold mb-4">{t.realityTitle}</h3>
          <ol className="space-y-3 text-xs text-slate-600 dark:text-slate-300 leading-relaxed">
            {t.realityItems.map((item, i) => (
              <li key={i} className="flex gap-3">
                <span className="font-mono text-amber-600 dark:text-amber-400 tabular-nums shrink-0">
                  0{i + 1}.
                </span>
                <span>{item}</span>
              </li>
            ))}
          </ol>
        </section>
      </div>
    </div>
  );
};
