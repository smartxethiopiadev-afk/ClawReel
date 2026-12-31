import React from "react";
import { BridgeMode, Language, RenderEngine, StudioConfig, TtsEngine, WhisperModel } from "../types";

interface ConfigViewProps {
  lang: Language;
  config: StudioConfig;
  onUpdate: (patch: Partial<StudioConfig>) => void;
  onReset: () => void;
}

export const ConfigView: React.FC<ConfigViewProps> = ({
  lang,
  config,
  onUpdate,
  onReset,
}) => {
  const isAm = lang === "am";

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-4">
        <p className="text-sm text-slate-600 dark:text-slate-400 max-w-2xl">
          {isAm
            ? "እዚህ የምትቀይረው ቅንብር በቀጥታ .github/workflows/clawreel.yml፣ Python ፋይሎችን እና Colab Notebook (.ipynb) ያዘምናል።"
            : "Every change updates .github/workflows/clawreel.yml, Python modules, and your Colab notebook dynamically."}
        </p>
        <button
          type="button"
          onClick={onReset}
          className="px-3.5 py-2 rounded-lg text-xs font-medium border border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap shrink-0 cursor-pointer"
        >
          {isAm ? "ወደ መጀመሪያው መልስ" : "Reset Defaults"}
        </button>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Part 1: GitHub Actions & Fallback Queue */}
        <section className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#131822] p-6 space-y-4">
          <div>
            <div className="text-xs font-mono text-amber-600 dark:text-amber-400">01</div>
            <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100">
              {isAm ? "GitHub Actions & Multiple Model Queue" : "GitHub Actions & Multiple Model Queue"}
            </h3>
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
              {isAm
                ? "workflow_dispatch ሲነሳ model_names ይጠይቃል — አንዱ እንቢ ሲል በራሱ ወደ ቀጣዩ ይሸጋገራል።"
                : "Prompts for comma-separated model_names at launch and stays alive until Telegram /stop."}
            </p>
          </div>

          <div className="space-y-3 pt-2">
            <div>
              <label className="block text-xs text-slate-600 dark:text-slate-400 mb-1">
                {isAm
                  ? "Default model_names (በኮማ የተለዩ — አማራጭ)"
                  : "Default model_names input (comma-separated)"}
              </label>
              <input
                type="text"
                value={config.modelNames}
                onChange={(e) => onUpdate({ modelNames: e.target.value })}
                placeholder="model-1, model-2, model-3"
                className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] px-3 py-2 text-xs font-mono text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-amber-500/50"
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs text-slate-600 dark:text-slate-400 mb-1">
                  Timeout (min, max 360)
                </label>
                <input
                  type="number"
                  min={30}
                  max={360}
                  value={config.githubWorkflowTimeoutMin}
                  onChange={(e) =>
                    onUpdate({
                      githubWorkflowTimeoutMin: Math.min(
                        360,
                        Math.max(30, Number(e.target.value) || 350)
                      ),
                    })
                  }
                  className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] px-3 py-2 text-xs font-mono tabular-nums text-slate-900 dark:text-slate-100"
                />
              </div>

              <div>
                <label className="block text-xs text-slate-600 dark:text-slate-400 mb-1">
                  Colab Poll Interval (sec)
                </label>
                <input
                  type="number"
                  min={5}
                  max={120}
                  value={config.pollIntervalSec}
                  onChange={(e) => onUpdate({ pollIntervalSec: Number(e.target.value) || 15 })}
                  className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] px-3 py-2 text-xs font-mono tabular-nums text-slate-900 dark:text-slate-100"
                />
              </div>
            </div>

            <label className="flex items-start gap-3 cursor-pointer pt-1">
              <input
                type="checkbox"
                checked={config.autoRestartWorkflow}
                onChange={(e) => onUpdate({ autoRestartWorkflow: e.target.checked })}
                className="mt-0.5 h-4 w-4 rounded border-slate-300 text-amber-500 focus:ring-amber-500"
              />
              <div>
                <div className="text-xs font-medium text-slate-900 dark:text-slate-100">
                  {isAm
                    ? "Auto-relaunch until Telegram /stop"
                    : "Auto-relaunch until Telegram /stop"}
                </div>
                <div className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                  {isAm
                    ? "የ GitHub 6 ሰዓት ገደብ ሲደርስ `/stop` ካልተላከ በራሱ አዲስ run ያስነሳል።"
                    : "Re-dispatches the workflow before GitHub's 6h limit unless you explicitly sent /stop."}
                </div>
              </div>
            </label>
          </div>
        </section>

        {/* Part 2: Google Colab Cookie Bridge */}
        <section className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#131822] p-6 space-y-4">
          <div>
            <div className="text-xs font-mono text-amber-600 dark:text-amber-400">02</div>
            <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100">
              {isAm ? "Google Colab Cookie Bridge" : "Google Colab Cookie Bridge"}
            </h3>
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
              {isAm
                ? "Playwright በ `COLAB_COOKIES_B64` secret Colab ይከፍታል፤ CAPTCHA ከመጣ Drive Queue Backup ይተካዋል።"
                : "Playwright launches Colab from COLAB_COOKIES_B64; Drive Queue stands ready if CAPTCHA triggers."}
            </p>
          </div>

          <div className="space-y-3 pt-2">
            <div>
              <label className="block text-xs text-slate-600 dark:text-slate-400 mb-1.5">
                Bridge Mode
              </label>
              <div className="grid grid-cols-3 gap-1.5 p-1 rounded-lg bg-slate-100 dark:bg-[#0B0E14]">
                {(
                  [
                    { id: "hybrid", label: "Cookie + Drive" },
                    { id: "playwright", label: "Cookie Only" },
                    { id: "drive-queue", label: "Drive Queue" },
                  ] as Array<{ id: BridgeMode; label: string }>
                ).map((mode) => (
                  <button
                    key={mode.id}
                    type="button"
                    onClick={() => onUpdate({ bridgeMode: mode.id })}
                    className={`py-2 px-2 text-xs font-medium rounded-md transition-colors whitespace-nowrap cursor-pointer ${
                      config.bridgeMode === mode.id
                        ? "bg-white dark:bg-slate-800 text-slate-900 dark:text-white shadow-sm"
                        : "text-slate-500 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200"
                    }`}
                  >
                    {mode.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-xs text-slate-600 dark:text-slate-400 mb-1">
                  Drive Queue Folder
                </label>
                <input
                  type="text"
                  value={config.driveFolderName}
                  onChange={(e) =>
                    onUpdate({ driveFolderName: e.target.value.trim() || "clawreel_jobs" })
                  }
                  className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] px-3 py-2 text-xs font-mono text-slate-900 dark:text-slate-100"
                />
              </div>

              <div>
                <label className="block text-xs text-slate-600 dark:text-slate-400 mb-1">
                  Master Notebook (.ipynb)
                </label>
                <input
                  type="text"
                  value={config.colabNotebookName}
                  onChange={(e) =>
                    onUpdate({
                      colabNotebookName: e.target.value.trim() || "clawreel_master_render.ipynb",
                    })
                  }
                  className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] px-3 py-2 text-xs font-mono text-slate-900 dark:text-slate-100"
                />
              </div>
            </div>
          </div>
        </section>

        {/* Part 3: Colab GPU Render Engine */}
        <section className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#131822] p-6 space-y-4">
          <div>
            <div className="text-xs font-mono text-amber-600 dark:text-amber-400">03</div>
            <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100">
              {isAm ? "Colab T4 GPU Render Engine" : "Colab T4 GPU Render Engine"}
            </h3>
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
              {isAm
                ? "Blender 4.2 + Smart Auto-Fix + edge-tts + faster-whisper + FFmpeg NVENC።"
                : "Blender 4.2 with Auto-Fix, edge-tts narration, faster-whisper subtitles, and NVENC."}
            </p>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 pt-2">
            <div>
              <label className="block text-xs text-slate-600 dark:text-slate-400 mb-1">
                Blender Engine
              </label>
              <select
                value={config.renderEngine}
                onChange={(e) => onUpdate({ renderEngine: e.target.value as RenderEngine })}
                className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] px-2.5 py-2 text-xs text-slate-900 dark:text-slate-100"
              >
                <option value="EEVEE">EEVEE (Fast)</option>
                <option value="CYCLES">CYCLES (GPU)</option>
              </select>
            </div>

            <div>
              <label className="block text-xs text-slate-600 dark:text-slate-400 mb-1">
                FPS
              </label>
              <select
                value={config.fps}
                onChange={(e) => onUpdate({ fps: Number(e.target.value) })}
                className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] px-2.5 py-2 text-xs font-mono tabular-nums text-slate-900 dark:text-slate-100"
              >
                <option value={24}>24 fps</option>
                <option value={30}>30 fps</option>
                <option value={60}>60 fps</option>
              </select>
            </div>

            <div>
              <label className="block text-xs text-slate-600 dark:text-slate-400 mb-1">
                Auto-Fix Retries
              </label>
              <input
                type="number"
                min={1}
                max={6}
                value={config.maxAutoFixRetries}
                onChange={(e) =>
                  onUpdate({
                    maxAutoFixRetries: Math.min(6, Math.max(1, Number(e.target.value) || 3)),
                  })
                }
                className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] px-3 py-2 text-xs font-mono tabular-nums text-slate-900 dark:text-slate-100"
              />
            </div>

            <div>
              <label className="block text-xs text-slate-600 dark:text-slate-400 mb-1">
                TTS Engine
              </label>
              <select
                value={config.ttsEngine}
                onChange={(e) => onUpdate({ ttsEngine: e.target.value as TtsEngine })}
                className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] px-2.5 py-2 text-xs text-slate-900 dark:text-slate-100"
              >
                <option value="edge-tts">Edge TTS (Amharic OK)</option>
                <option value="gemini-tts">Gemini TTS</option>
                <option value="kokoro">Kokoro TTS</option>
              </select>
            </div>

            <div className="col-span-2">
              <label className="block text-xs text-slate-600 dark:text-slate-400 mb-1">
                faster-whisper GPU Model
              </label>
              <select
                value={config.whisperModel}
                onChange={(e) => onUpdate({ whisperModel: e.target.value as WhisperModel })}
                className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] px-2.5 py-2 text-xs text-slate-900 dark:text-slate-100"
              >
                <option value="base">base</option>
                <option value="small">small (Balanced)</option>
                <option value="medium">medium</option>
                <option value="large-v3">large-v3</option>
              </select>
            </div>
          </div>
        </section>

        {/* Part 4: Delivery & GitHub Secrets */}
        <section className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#131822] p-6 space-y-4">
          <div>
            <div className="text-xs font-mono text-amber-600 dark:text-amber-400">04</div>
            <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100">
              {isAm ? "GitHub Actions Secrets ዝርዝር" : "Required GitHub Actions Secrets"}
            </h3>
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
              {isAm
                ? "ሁሉም API tokens እና cookies የሚቀመጡት GitHub Repo Secrets ውስጥ ብቻ ነው።"
                : "Store all credentials exclusively inside GitHub Actions Secrets — never in repo files."}
            </p>
          </div>

          <ul className="divide-y divide-slate-200 dark:divide-slate-800 text-xs">
            {[
              ["GEMINI_API_KEY", isAm ? "Official Gemini API key" : "Official Gemini API key"],
              ["TELEGRAM_BOT_TOKEN", isAm ? "ከ @BotFather የሚገኝ Token" : "Bot token from @BotFather"],
              ["TELEGRAM_CHAT_ID", isAm ? "የራስህ Telegram Chat ID (ደህንነት)" : "Authorized numeric chat ID"],
              ["COLAB_COOKIES_B64", isAm ? "cookies.json በ base64 የተቀየረ" : "Base64-encoded Colab cookies.json"],
              ["COLAB_NOTEBOOK_URL", isAm ? "የ Colab Master Notebook URL" : "Colab notebook share/open URL"],
              ["GOOGLE_DRIVE_FOLDER_ID", isAm ? "የ Queue folder ID" : "Drive queue folder ID"],
              ["GOOGLE_SERVICE_ACCOUNT_JSON", isAm ? "የ Drive Service Account JSON" : "Service account JSON"],
            ].map(([name, desc]) => (
              <li key={name} className="py-2 flex items-center justify-between gap-3">
                <span className="font-mono text-slate-900 dark:text-slate-100">{name}</span>
                <span className="text-slate-500 dark:text-slate-400 text-right">{desc}</span>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </div>
  );
};
