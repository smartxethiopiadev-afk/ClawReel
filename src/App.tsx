import { useEffect, useMemo, useState } from "react";
import JSZip from "jszip";
import {
  Clapperboard,
  MessageSquareCode,
  SlidersHorizontal,
  Wrench,
  FolderArchive,
  Download,
  Menu,
  X,
  Sun,
  Moon,
} from "lucide-react";
import {
  ActiveView,
  DirectorResponse,
  Language,
  ModelInfo,
  SavedProject,
  StudioConfig,
} from "./types";
import { copy, DEFAULT_CONFIG, parseModelQueue, SAMPLE_TOPIC } from "./i18n";
import { generateStudioBundle } from "./lib/generators";
import { DirectorView } from "./components/DirectorView";
import { TelegramFlowView } from "./components/TelegramFlowView";
import { ConfigView } from "./components/ConfigView";
import { AutoFixView } from "./components/AutoFixView";
import { BundleView } from "./components/BundleView";

const STORAGE_CONFIG = "clawreel_studio_config_v2";
const STORAGE_PROJECTS = "clawreel_studio_projects_v2";
const STORAGE_LANG = "clawreel_studio_lang_v1";
const STORAGE_THEME = "clawreel_studio_theme_v1";

function loadJson<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}

export default function App() {
  const [lang, setLang] = useState<Language>(() => {
    const saved = localStorage.getItem(STORAGE_LANG);
    return saved === "en" || saved === "am" ? saved : "am";
  });
  const [theme, setTheme] = useState<"dark" | "light">(() => {
    const saved = localStorage.getItem(STORAGE_THEME);
    return saved === "light" || saved === "dark" ? saved : "dark";
  });
  // Default straight to the clean pure-Python GitHub Repo Files view
  const [activeView, setActiveView] = useState<ActiveView>("bundle");
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const [config, setConfig] = useState<StudioConfig>(() => ({
    ...DEFAULT_CONFIG,
    ...loadJson<Partial<StudioConfig>>(STORAGE_CONFIG, {}),
  }));
  const [savedProjects, setSavedProjects] = useState<SavedProject[]>(() =>
    loadJson<SavedProject[]>(STORAGE_PROJECTS, [])
  );
  const [topic, setTopic] = useState(SAMPLE_TOPIC);
  const [activeResponse, setActiveResponse] = useState<DirectorResponse | null>(null);

  const [availableModels, setAvailableModels] = useState<ModelInfo[]>([]);
  const [isFetchingModels, setIsFetchingModels] = useState(false);
  const [fetchModelsError, setFetchModelsError] = useState<string | null>(null);

  const [isGenerating, setIsGenerating] = useState(false);
  const [generateError, setGenerateError] = useState<string | null>(null);
  const [isZipping, setIsZipping] = useState(false);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    localStorage.setItem(STORAGE_THEME, theme);
  }, [theme]);

  useEffect(() => {
    localStorage.setItem(STORAGE_LANG, lang);
  }, [lang]);

  useEffect(() => {
    localStorage.setItem(STORAGE_CONFIG, JSON.stringify(config));
  }, [config]);

  useEffect(() => {
    localStorage.setItem(STORAGE_PROJECTS, JSON.stringify(savedProjects));
  }, [savedProjects]);

  const t = copy(lang);
  const bundleFiles = useMemo(
    () => generateStudioBundle(config, activeResponse),
    [config, activeResponse]
  );
  const queue = parseModelQueue(config.modelNames);

  const handleUpdateConfig = (patch: Partial<StudioConfig>) => {
    setConfig((prev) => ({ ...prev, ...patch }));
  };

  const handleFetchModels = async (): Promise<ModelInfo[]> => {
    setIsFetchingModels(true);
    setFetchModelsError(null);
    try {
      const res = await fetch("/api/models");
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.error || "Unable to fetch API models");
      }
      const list = (data.models ?? []) as ModelInfo[];
      setAvailableModels(list);
      return list;
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to fetch models";
      setFetchModelsError(msg);
      throw err;
    } finally {
      setIsFetchingModels(false);
    }
  };

  const handleGenerateTopic = async (topicText: string): Promise<DirectorResponse | null> => {
    setGenerateError(null);
    setIsGenerating(true);
    try {
      const res = await fetch("/api/director/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          topic: topicText,
          modelNames: queue,
          durationSeconds: config.durationSeconds,
          aspectRatio: config.aspectRatio,
          renderEngine: config.renderEngine,
          fps: config.fps,
          ttsEngine: config.ttsEngine,
          whisperModel: config.whisperModel,
          narrationLanguage: config.narrationLanguage,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.error || "Director generation failed");
      }
      const response = data as DirectorResponse;
      setActiveResponse(response);
      setTopic(topicText);

      const newEntry: SavedProject = {
        id: `${Date.now()}`,
        topic: topicText,
        createdAt: response.generatedAt,
        modelUsed: response.modelUsed,
        aspectRatio: config.aspectRatio,
        renderEngine: config.renderEngine,
        durationSeconds: config.durationSeconds,
        response,
      };
      setSavedProjects((prev) => [newEntry, ...prev].slice(0, 12));
      return response;
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Director generation failed";
      setGenerateError(msg);
      throw err;
    } finally {
      setIsGenerating(false);
    }
  };

  const handleGenerate = async () => {
    try {
      await handleGenerateTopic(topic);
    } catch {
      // Surfaced via generateError
    }
  };

  const handleDownloadZip = async () => {
    setIsZipping(true);
    try {
      const zip = new JSZip();
      for (const file of bundleFiles) {
        zip.file(file.path, file.content);
      }
      const blob = await zip.generateAsync({ type: "blob" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "clawreel-python-repo.zip";
      a.click();
      URL.revokeObjectURL(url);
    } finally {
      setIsZipping(false);
    }
  };

  const navItems: Array<{ id: ActiveView; label: string; icon: typeof Clapperboard }> = [
    { id: "bundle", label: t.nav.bundle, icon: FolderArchive },
    { id: "telegram", label: t.nav.telegram, icon: MessageSquareCode },
    { id: "director", label: t.nav.director, icon: Clapperboard },
    { id: "config", label: t.nav.config, icon: SlidersHorizontal },
    { id: "autofix", label: t.nav.autofix, icon: Wrench },
  ];

  const handleSelectNav = (id: ActiveView) => {
    setActiveView(id);
    setMobileMenuOpen(false);
  };

  return (
    <div className="min-h-screen bg-slate-50 dark:bg-[#0B0E14] text-slate-900 dark:text-slate-100 flex">
      <aside className="hidden lg:flex lg:flex-col lg:w-64 lg:shrink-0 border-r border-slate-200 dark:border-slate-800 bg-white dark:bg-[#0F131C] sticky top-0 h-screen">
        <div className="h-16 px-6 flex items-center border-b border-slate-200 dark:border-slate-800">
          <span className="font-display text-base font-bold tracking-tight text-slate-900 dark:text-white whitespace-nowrap">
            {t.brand}
          </span>
        </div>

        <nav className="flex-1 px-3 py-5 space-y-1">
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = activeView === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => handleSelectNav(item.id)}
                className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium transition-colors whitespace-nowrap cursor-pointer ${
                  active
                    ? "bg-amber-500/12 text-amber-700 dark:text-amber-400"
                    : "text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800/60 hover:text-slate-900 dark:hover:text-slate-200"
                }`}
              >
                <Icon className="w-4 h-4 shrink-0" />
                <span className="truncate">{item.label}</span>
              </button>
            );
          })}
        </nav>

        <div className="p-5 border-t border-slate-200 dark:border-slate-800 space-y-1.5">
          <div className="text-xs text-slate-500 dark:text-slate-400">
            {lang === "am" ? "Fallback Queue" : "Fallback Queue"}
          </div>
          <div className="text-xs font-mono text-slate-800 dark:text-slate-200 truncate">
            {queue.length > 0 ? queue.join(", ") : lang === "am" ? "አልተገባም" : "Not set"}
          </div>
          <div className="text-[11px] text-slate-500 tabular-nums pt-1">
            {bundleFiles.length} {t.bundle.filesCount} · 100% Python
          </div>
        </div>
      </aside>

      {mobileMenuOpen && (
        <div className="fixed inset-0 z-50 lg:hidden flex">
          <div
            className="fixed inset-0 bg-black/50"
            onClick={() => setMobileMenuOpen(false)}
            aria-hidden="true"
          />
          <aside className="relative w-64 max-w-[80vw] bg-white dark:bg-[#0F131C] border-r border-slate-200 dark:border-slate-800 flex flex-col h-full">
            <div className="h-16 px-5 flex items-center justify-between border-b border-slate-200 dark:border-slate-800">
              <span className="font-display text-base font-bold">{t.brand}</span>
              <button
                type="button"
                onClick={() => setMobileMenuOpen(false)}
                aria-label="Close menu"
                className="p-1.5 text-slate-500"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
            <nav className="flex-1 px-3 py-4 space-y-1">
              {navItems.map((item) => {
                const Icon = item.icon;
                const active = activeView === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => handleSelectNav(item.id)}
                    className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium ${
                      active
                        ? "bg-amber-500/12 text-amber-700 dark:text-amber-400"
                        : "text-slate-600 dark:text-slate-400"
                    }`}
                  >
                    <Icon className="w-4 h-4 shrink-0" />
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </nav>
          </aside>
        </div>
      )}

      <div className="flex-1 min-w-0 flex flex-col">
        <header className="h-16 sticky top-0 z-30 border-b border-slate-200 dark:border-slate-800 bg-white/95 dark:bg-[#0B0E14]/95 backdrop-blur px-4 sm:px-6 lg:px-8 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              aria-label="Open menu"
              className="lg:hidden p-2 -ml-2 text-slate-600 dark:text-slate-300"
            >
              <Menu className="w-5 h-5" />
            </button>
            <div className="flex items-center gap-2 text-sm min-w-0">
              <span className="hidden sm:inline text-slate-500 dark:text-slate-400 whitespace-nowrap">
                {t.brand}
              </span>
              <span className="hidden sm:inline text-slate-400 dark:text-slate-600">/</span>
              <h1 className="font-display font-semibold text-slate-900 dark:text-slate-100 truncate">
                {t.sectionTitles[activeView]}
              </h1>
            </div>
          </div>

          <div className="flex items-center gap-2 sm:gap-3 shrink-0">
            <button
              type="button"
              onClick={() => setLang((prev) => (prev === "am" ? "en" : "am"))}
              className="px-2.5 py-1.5 rounded-md text-xs font-medium border border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap shrink-0 cursor-pointer"
            >
              {lang === "am" ? "EN" : "አማ"}
            </button>

            <button
              type="button"
              onClick={() => setTheme((prev) => (prev === "dark" ? "light" : "dark"))}
              aria-label="Toggle theme"
              className="p-2 rounded-md border border-slate-300 dark:border-slate-700 text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 cursor-pointer shrink-0"
            >
              {theme === "dark" ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
            </button>

            <button
              type="button"
              onClick={handleDownloadZip}
              disabled={isZipping}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold bg-amber-500 text-slate-950 hover:bg-amber-400 disabled:opacity-50 transition-colors whitespace-nowrap shrink-0 cursor-pointer"
            >
              <Download className="w-3.5 h-3.5" />
              <span className="hidden sm:inline">{t.downloadZip}</span>
              <span className="sm:hidden">ZIP</span>
            </button>
          </div>
        </header>

        <main className="flex-1 px-4 sm:px-6 lg:px-8 py-6 max-w-[1360px] w-full mx-auto">
          {activeView === "bundle" && (
            <BundleView
              lang={lang}
              files={bundleFiles}
              onDownloadZip={handleDownloadZip}
              isZipping={isZipping}
            />
          )}

          {activeView === "telegram" && (
            <TelegramFlowView
              lang={lang}
              config={config}
              onUpdateConfig={handleUpdateConfig}
              availableModels={availableModels}
              onFetchModels={handleFetchModels}
              activeResponse={activeResponse}
              onGenerateTopic={handleGenerateTopic}
            />
          )}

          {activeView === "director" && (
            <DirectorView
              lang={lang}
              config={config}
              onUpdateConfig={handleUpdateConfig}
              availableModels={availableModels}
              onFetchModels={async () => {
                try {
                  await handleFetchModels();
                } catch {
                  // surfaced via fetchModelsError
                }
              }}
              isFetchingModels={isFetchingModels}
              fetchModelsError={fetchModelsError}
              topic={topic}
              onTopicChange={setTopic}
              activeResponse={activeResponse}
              onGenerate={handleGenerate}
              isGenerating={isGenerating}
              generateError={generateError}
              savedProjects={savedProjects}
              onLoadProject={(p) => {
                setTopic(p.topic);
                setActiveResponse(p.response);
              }}
              onDeleteProject={(id) =>
                setSavedProjects((prev) => prev.filter((item) => item.id !== id))
              }
              onJumpToBundle={() => setActiveView("bundle")}
              onJumpToTelegram={() => setActiveView("telegram")}
            />
          )}

          {activeView === "config" && (
            <ConfigView
              lang={lang}
              config={config}
              onUpdate={handleUpdateConfig}
              onReset={() => setConfig(DEFAULT_CONFIG)}
            />
          )}

          {activeView === "autofix" && (
            <AutoFixView
              lang={lang}
              config={config}
              onUpdateModelNames={(raw) => handleUpdateConfig({ modelNames: raw })}
              availableModels={availableModels}
              onFetchModels={async () => {
                try {
                  await handleFetchModels();
                } catch {
                  // surfaced via fetchModelsError
                }
              }}
              isFetchingModels={isFetchingModels}
              fetchModelsError={fetchModelsError}
              activeBlenderScript={activeResponse?.plan.blenderScript || ""}
              onApplyFixedScript={(fixedCode) => {
                if (!activeResponse) return;
                setActiveResponse({
                  ...activeResponse,
                  plan: {
                    ...activeResponse.plan,
                    blenderScript: fixedCode,
                  },
                });
                setActiveView("director");
              }}
            />
          )}
        </main>
      </div>
    </div>
  );
}
