import React, { useState, useRef, useEffect } from "react";
import { Send, Trash2, ShieldAlert } from "lucide-react";
import { DirectorResponse, Language, ModelInfo, StudioConfig } from "../types";
import { copy, parseModelQueue, SAMPLE_TOPIC } from "../i18n";

interface ChatMessage {
  id: string;
  sender: "user" | "bot";
  text: string;
  time: string;
}

interface TelegramFlowViewProps {
  lang: Language;
  config: StudioConfig;
  onUpdateConfig: (patch: Partial<StudioConfig>) => void;
  availableModels: ModelInfo[];
  onFetchModels: () => Promise<ModelInfo[]>;
  activeResponse: DirectorResponse | null;
  onGenerateTopic: (topic: string) => Promise<DirectorResponse | null>;
}

function nowTime(): string {
  return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export const TelegramFlowView: React.FC<TelegramFlowViewProps> = ({
  lang,
  config,
  onUpdateConfig,
  onFetchModels,
  activeResponse,
  onGenerateTopic,
}) => {
  const t = copy(lang).telegram;
  const isAm = lang === "am";

  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      id: "init-1",
      sender: "bot",
      time: nowTime(),
      text: isAm
        ? "ClawReel GitHub Action ዝግጁ ነው (100% Python)።\n`/start`, `/models`, `/api_models`, `/set_models m1, m2`, የቪዲዮ ርዕስ፣ `/run`, `/shot`, ወይም `/stop` ይላኩ።"
        : "ClawReel GitHub Action ready (100% Python).\nTry `/start`, `/models`, `/api_models`, `/set_models m1, m2`, any video topic, `/run`, `/shot`, or `/stop`.",
    },
  ]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [lastJobId, setLastJobId] = useState<string | null>(null);
  const [stopped, setStopped] = useState(false);
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const pushMsg = (sender: "user" | "bot", text: string) => {
    setMessages((prev) => [
      ...prev,
      { id: `${Date.now()}-${Math.random()}`, sender, text, time: nowTime() },
    ]);
  };

  const runCommand = async (rawText: string) => {
    const raw = rawText.trim();
    if (!raw || busy) return;
    pushMsg("user", raw);
    setInput("");
    setBusy(true);

    try {
      const lower = raw.toLowerCase();
      const queue = parseModelQueue(config.modelNames);

      if (lower === "/start" || lower === "start") {
        setStopped(false);
        pushMsg(
          "bot",
          isAm
            ? `ClawReel ONLINE (GitHub Actions)\nFallback Queue: ${queue.join(", ") || "ባዶ (Empty)"}\nBridge: ${config.bridgeMode}\nAuto-Restart: ${config.autoRestartWorkflow ? "ON" : "OFF"}\n\nትእዛዞች:\n/models · /api_models · /set_models m1, m2\n/run · /shot · /status · /stop`
            : `ClawReel ONLINE (GitHub Actions)\nFallback Queue: ${queue.join(", ") || "Empty"}\nBridge: ${config.bridgeMode}\nAuto-Restart: ${config.autoRestartWorkflow ? "ON" : "OFF"}\n\nCommands:\n/models · /api_models · /set_models m1, m2\n/run · /shot · /status · /stop`
        );
        return;
      }

      if (lower === "/stop" || lower === "stop") {
        setStopped(true);
        pushMsg(
          "bot",
          isAm
            ? "`.clawreel_stop` ተጽፏል። GitHub Action በንጽሕና ቆሟል — auto-restart ተሰርዟል።"
            : "`.clawreel_stop` written. GitHub Action stopped cleanly and auto-restart is disabled."
        );
        return;
      }

      if (lower === "/models" || lower === "models") {
        if (queue.length === 0) {
          pushMsg(
            "bot",
            isAm
              ? "Queue ባዶ ነው። `/set_models model-1, model-2` ይላኩ።"
              : "Fallback queue is empty. Send `/set_models model-1, model-2`."
          );
          return;
        }
        const lines = queue
          .map((m, idx) => `${idx + 1}. ${m}${idx === 0 ? " (ACTIVE)" : ""}`)
          .join("\n");
        pushMsg("bot", `ClawReel Model Fallback Queue:\n${lines}`);
        return;
      }

      if (lower === "/api_models" || lower === "api-models") {
        pushMsg("bot", isAm ? "ከ Gemini API ሞዴሎችን በማምጣት ላይ..." : "Fetching live Gemini API models...");
        const list = await onFetchModels();
        if (list.length === 0) {
          pushMsg("bot", isAm ? "ምንም ሞዴል አልተገኘም።" : "No models returned.");
        } else {
          const preview = list
            .slice(0, 18)
            .map((m) => `- ${m.id}`)
            .join("\n");
          pushMsg(
            "bot",
            `${preview}${list.length > 18 ? `\n... (+${list.length - 18} more)` : ""}\n\n/set_models m1, m2, m3`
          );
        }
        return;
      }

      if (lower.startsWith("/set_models ") || lower.startsWith("set-model ")) {
        const payload = raw.replace(/^(\/set_models|set-model)\s+/i, "").trim();
        const parsed = parseModelQueue(payload);
        if (parsed.length === 0) {
          pushMsg("bot", isAm ? "ትክክለኛ Model IDs ያስገቡ።" : "Provide at least one Model ID.");
          return;
        }
        onUpdateConfig({ modelNames: parsed.join(", ") });
        pushMsg(
          "bot",
          isAm
            ? `Fallback Queue ተዘምኗል (${parsed.length} ሞዴሎች):\n${parsed
                .map((m, i) => `${i + 1}. ${m}`)
                .join("\n")}`
            : `Updated fallback queue (${parsed.length} models):\n${parsed
                .map((m, i) => `${i + 1}. ${m}`)
                .join("\n")}`
        );
        return;
      }

      if (lower === "/shot") {
        pushMsg(
          "bot",
          isAm
            ? "Playwright በ `cookies.json` Google Colab ከፍቶ Screenshot በመውሰድ ላይ... (በ GitHub Actions ላይ screenshot ፎቶ ይልካል)።"
            : "Playwright opened Colab via `cookies.json` to capture a live screenshot (sent as Telegram photo on GitHub Actions)."
        );
        return;
      }

      if (lower === "/status" || lower === "status") {
        pushMsg(
          "bot",
          `State: ${stopped ? "STOPPED by user" : "RUNNING (until /stop)"}\nModels: ${
            queue.join(" → ") || "None"
          }\nBridge: ${config.bridgeMode}\nLast job: ${lastJobId || "None"}`
        );
        return;
      }

      if (lower === "/run" || lower === "run") {
        if (!activeResponse) {
          pushMsg(
            "bot",
            isAm
              ? "ዝግጁ የሆነ Script / 3D ዕቅድ የለም። በመጀመሪያ የ YouTube ርዕስ ይላኩ።"
              : "No prepared package yet. Send a YouTube topic first."
          );
          return;
        }
        const jobId = `job_${new Date().toISOString().replace(/[-:T.Z]/g, "").slice(0, 14)}`;
        setLastJobId(jobId);
        pushMsg(
          "bot",
          `Job ${jobId} uploaded to Drive (${config.driveFolderName}/).\nOpening Google Colab via Playwright + cookies.json (${config.colabNotebookName}, T4 ${config.renderEngine})...`
        );
        return;
      }

      if (queue.length === 0) {
        pushMsg(
          "bot",
          isAm
            ? "ሞዴሎች አልተገቡም። መጀመሪያ `/api_models` ወይም `/set_models m1, m2` ይበሉ።"
            : "No models configured yet. Run `/api_models` or `/set_models m1, m2` first."
        );
        return;
      }

      pushMsg(
        "bot",
        isAm
          ? `Fallback Queue በመጠቀም (${queue[0]} → ...) Script + Blender bpy በማዘጋጀት ላይ...`
          : `Generating via fallback queue (${queue[0]} → ...)...`
      );
      const res = await onGenerateTopic(raw);
      if (res) {
        const failed = (res.attempts || []).filter((a) => !a.ok);
        const failTrace =
          failed.length > 0
            ? "\nFallback rotations:\n" +
              failed.map((f) => `- ${f.model} failed → rotated`).join("\n") +
              "\n"
            : "";
        pushMsg(
          "bot",
          `${failTrace}Ready: ${res.plan.title}\nModel used: ${res.modelUsed}\nScenes: ${res.plan.scenes.length} · Est. render: ~${res.plan.estimatedRenderMinutes} min\n\nReply /run to launch Colab via cookie.`
        );
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Command failed";
      pushMsg("bot", `Error: ${msg}`);
    } finally {
      setBusy(false);
    }
  };

  const simulateCaptchaFallback = () => {
    pushMsg(
      "bot",
      isAm
        ? `[Live /shot Alert]\nPlaywright Cookie Google reCAPTCHA አጋጥሞታል።\n\nወዲያውኑ ወደ Drive Queue (${config.driveFolderName}/) ተቀይሯል — በስልክ Chrome ላይ ${config.colabNotebookName} ን 1 ጊዜ Run all ይጫኑ።`
        : `[Live /shot Alert]\nPlaywright Cookie hit Google reCAPTCHA.\n\nFallback to Drive Queue (${config.driveFolderName}/) activated — open ${config.colabNotebookName} on phone Chrome and tap Run all once.`
    );
  };

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
      <div className="lg:col-span-8 flex flex-col rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#131822] overflow-hidden min-h-[540px]">
        <div className="px-5 py-3.5 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
              ClawReel Telegram Bot Console
            </h3>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              {t.subtitle}
            </p>
          </div>
          <button
            type="button"
            onClick={() => setMessages(messages.slice(0, 1))}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-md text-xs text-slate-500 hover:text-slate-900 dark:hover:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 cursor-pointer shrink-0"
          >
            <Trash2 className="w-3.5 h-3.5" />
            {t.clear}
          </button>
        </div>

        <div className="flex-1 p-5 space-y-3 overflow-y-auto max-h-[420px] bg-slate-50/70 dark:bg-[#0B0E14]">
          {messages.map((m) => (
            <div
              key={m.id}
              className={`flex ${m.sender === "user" ? "justify-end" : "justify-start"}`}
            >
              <div
                className={`max-w-[85%] rounded-xl px-4 py-2.5 text-xs leading-relaxed whitespace-pre-wrap ${
                  m.sender === "user"
                    ? "bg-amber-500 text-slate-950 font-medium"
                    : "bg-white dark:bg-[#131822] text-slate-800 dark:text-slate-200 border border-slate-200 dark:border-slate-800"
                }`}
              >
                <div>{m.text}</div>
                <div
                  className={`mt-1 text-[10px] tabular-nums ${
                    m.sender === "user" ? "text-slate-900/70" : "text-slate-400"
                  }`}
                >
                  {m.time}
                </div>
              </div>
            </div>
          ))}
          <div ref={endRef} />
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            runCommand(input);
          }}
          className="p-3 border-t border-slate-200 dark:border-slate-800 flex items-center gap-2 bg-white dark:bg-[#131822]"
        >
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={t.inputPlaceholder}
            disabled={busy}
            className="flex-1 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-[#0B0E14] px-3.5 py-2.5 text-xs text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-amber-500/50"
          />
          <button
            type="submit"
            disabled={busy || !input.trim()}
            className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-lg text-xs font-semibold bg-amber-500 text-slate-950 hover:bg-amber-400 disabled:opacity-40 cursor-pointer shrink-0"
          >
            <Send className="w-3.5 h-3.5" />
            {t.send}
          </button>
        </form>
      </div>

      <aside className="lg:col-span-4 space-y-4">
        <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#131822] p-5 space-y-3">
          <h4 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            {isAm ? "ፈጣን ትእዛዞች" : "Quick Commands"}
          </h4>
          <div className="flex flex-col gap-2">
            {[
              "/start",
              "/models",
              "/api_models",
              SAMPLE_TOPIC,
              "/run",
              "/shot",
              "/status",
              "/stop",
            ].map((cmd) => (
              <button
                key={cmd}
                type="button"
                disabled={busy}
                onClick={() => runCommand(cmd)}
                className="text-left px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-[#0B0E14] hover:border-amber-500/60 text-xs font-mono text-slate-700 dark:text-slate-300 truncate cursor-pointer transition-colors"
              >
                {cmd}
              </button>
            ))}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#131822] p-5 space-y-3">
          <h4 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            {isAm ? "CAPTCHA Backup ሙከራ" : "CAPTCHA Fallback Check"}
          </h4>
          <button
            type="button"
            onClick={simulateCaptchaFallback}
            className="w-full inline-flex items-center justify-center gap-2 px-3.5 py-2 rounded-lg text-xs font-medium border border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 cursor-pointer"
          >
            <ShieldAlert className="w-3.5 h-3.5 text-amber-500" />
            {t.simulateCaptcha}
          </button>
        </div>
      </aside>
    </div>
  );
};
