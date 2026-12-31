import { Language, StudioConfig } from "./types";

export const DEFAULT_CONFIG: StudioConfig = {
  modelNames: "",
  bridgeMode: "hybrid",
  driveFolderName: "clawreel_jobs",
  colabNotebookName: "clawreel_master_render.ipynb",
  renderEngine: "EEVEE",
  aspectRatio: "9:16",
  fps: 30,
  durationSeconds: 45,
  ttsEngine: "edge-tts",
  whisperModel: "small",
  narrationLanguage: "Amharic",
  maxAutoFixRetries: 3,
  telegramLimitMb: 50,
  enableYoutubeDraftUpload: false,
  githubWorkflowTimeoutMin: 350,
  autoRestartWorkflow: true,
  pollIntervalSec: 15,
};

export const SAMPLE_TOPIC =
  "ስለ ፀሐይ እና ፕላኔቶች ዙረት የ 45 ሰከንድ 3D YouTube Shorts ሥራልኝ";

export const SAMPLE_BPY_ERROR = `Traceback (most recent call last):
  File "/content/clawreel_job/scene.py", line 42, in <module>
    bpy.context.scene.render.engine = 'BLENDER_EEVEE'
TypeError: bpy_struct: item.attr = val: enum "BLENDER_EEVEE" not found in ('BLENDER_EEVEE_NEXT', 'BLENDER_WORKBENCH', 'CYCLES')`;

export const SAMPLE_BROKEN_BPY = `import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = 'BLENDER_EEVEE'
scene.render.resolution_x = 1080
scene.render.resolution_y = 1920
scene.frame_end = 1350

bpy.ops.mesh.primitive_uv_sphere_add(radius=2.0, location=(0, 0, 0))
sun = bpy.context.active_object
mat = bpy.data.materials.new(name="SunMat")
mat.use_nodes = True
bsdf = mat.node_tree.nodes.get("Principled BSDF")
bsdf.inputs["Emission"].default_value = (1.0, 0.7, 0.2, 1.0)
sun.data.materials.append(mat)

scene.render.filepath = "/content/render_output/scene.mp4"
bpy.ops.render.render(animation=True)
`;

export function parseModelQueue(raw: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const part of raw.split(/[\n,;]+/)) {
    const id = part.replace(/^models\//, "").trim();
    if (!id || seen.has(id)) continue;
    seen.add(id);
    out.push(id);
  }
  return out;
}

export function copy(lang: Language) {
  const isAm = lang === "am";
  return {
    brand: "ClawReel",
    downloadZip: isAm ? "Python Repo ZIP አውርድ" : "Download Python Repo",
    nav: {
      bundle: isAm ? "GitHub Repo ፋይሎች" : "GitHub Repo Files",
      telegram: isAm ? "Telegram ቁጥጥር" : "Telegram Control",
      director: isAm ? "3D Director ሙከራ" : "Director Test",
      config: isAm ? "Action እና Colab ቅንብር" : "Action & Colab Config",
      autofix: isAm ? "Auto-Fix ላብ" : "Auto-Fix Lab",
    },
    sectionTitles: {
      bundle: isAm ? "ClawReel Pure Python Repo (GitHub Actions)" : "ClawReel Pure Python Repo (GitHub Actions)",
      telegram: isAm ? "Telegram Bot ሙሉ ቁጥጥር" : "Full Telegram Bot Control",
      director: isAm ? "Multi-Model 3D Director ሙከራ" : "Multi-Model 3D Director Test",
      config: isAm ? "GitHub Actions + Colab ቅንብር" : "GitHub Actions & Colab Config",
      autofix: isAm ? "Blender Smart Auto-Fix ላብ" : "Blender Smart Auto-Fix Lab",
    },
    modelGate: {
      heading: isAm ? "Multiple Model Fallback Queue" : "Multiple Model Fallback Queue",
      desc: isAm
        ? "በኮማ (,) የተለዩ ብዙ Model IDs ያስገቡ። GitHub Actions ሲነሳም ልክ እንደዚህ ይጠይቅሃል — አንዱ እንቢ ሲል በራሱ ወደ ቀጣዩ ይሸጋገራል።"
        : "Enter multiple comma-separated Model IDs. GitHub Actions prompts for this exact list at launch and rotates automatically when any model fails.",
      fetchBtn: isAm ? "API Models አሳይ" : "Fetch API Models",
      fetching: isAm ? "በመጫን ላይ..." : "Fetching...",
      setBtn: isAm ? "Queue አስቀምጥ" : "Save Queue",
      inputPlaceholder: isAm
        ? "model-1, model-2, model-3"
        : "model-1, model-2, model-3",
      activeLabel: isAm ? "Fallback Queue:" : "Fallback Queue:",
      noneSelected: isAm ? "ምንም አልተገባም" : "Empty",
    },
    director: {
      topicLabel: isAm ? "የ YouTube ርዕስ / Prompt" : "YouTube Topic / Prompt",
      topicPlaceholder: isAm
        ? "ምሳሌ: ስለ ፀሐይ እና ፕላኔቶች ዙረት የ 45 ሰከንድ 3D YouTube Shorts..."
        : "e.g. Create a 45-second 3D YouTube Short about the sun and orbiting planets...",
      generateBtn: isAm ? "በ Fallback Queue ፍጠር" : "Generate via Fallback Queue",
      generating: isAm ? "ሞዴሎችን በመሞከር ላይ..." : "Running fallback queue...",
      readyBanner: isAm
        ? "ተዘጋጅቷል — አሁን Telegram ቁጥጥር ላይ `/run` ይበሉ ወይም ሙሉ Python ZIP ያውርዱ።"
        : "Ready — run `/run` in Telegram Control or download the pure Python repo ZIP.",
      tabScript: isAm ? "YouTube Script" : "YouTube Script",
      tabBlender: isAm ? "Blender bpy ኮድ" : "Blender bpy Code",
      tabEdit: isAm ? "Video Edit Plan" : "Video Edit Plan",
      historyTitle: isAm ? "የተቀመጡ ፕሮጀክቶች" : "Saved Projects",
      emptyHistory: isAm
        ? "ገና የተቀመጠ ፕሮጀክት የለም።"
        : "No saved projects yet.",
      copyCode: isAm ? "ኮድ ቅዳ" : "Copy Code",
      copied: isAm ? "ተቀድቷል" : "Copied",
      downloadPy: isAm ? "scene.py አውርድ" : "Download scene.py",
      realityTitle: isAm ? "የ ClawReel ዋና መርሆዎች" : "ClawReel Core Behavior",
      realityItems: isAm
        ? [
            "Repo-ው 100% Python ነው፤ ምንም HTML/UI ፋይል አያስፈልግም፣ የትኛውም sample HTML በ .gitignore ተዘግቷል።",
            "GitHub Actions ሲነሳ multiple model_names ይጠይቃል — አንዱ እንቢ ሲል (429/404/error) ወዲያው ወደ ቀጣዩ ይቀይራል።",
            "Bot-ኡ `/stop` እስክትለው ድረስ ሥራውን አያቆምም (350m timeout + አማራጭ auto-relaunch keep-alive)።",
          ]
        : [
            "Exported repo is 100% pure Python with zero HTML/UI files; sample HTML, cookies, and media are blocked in .gitignore.",
            "GitHub Actions asks for comma-separated model_names at launch and automatically rotates to the next model on any error.",
            "Bot stays alive until you explicitly send /stop from your authorized Telegram chat (350m run + optional auto-relaunch).",
          ],
    },
    telegram: {
      subtitle: isAm
        ? "ሁሉንም ነገር ከ Telegram የሚቆጣጠሩበትን እውነተኛ የ ClawReel ትእዛዞች እዚህ ይሞክሩ።"
        : "Test the exact Telegram bot commands that control your ClawReel GitHub Action.",
      inputPlaceholder: isAm
        ? "/start, /models, /api_models, /set_models a,b, ርዕስ, /run, /shot, /stop"
        : "/start, /models, /api_models, /set_models a,b, topic, /run, /shot, /stop",
      send: isAm ? "ላክ" : "Send",
      clear: isAm ? "አጽዳ" : "Clear",
      simulateCaptcha: isAm ? "CAPTCHA Backup (/shot → Drive)" : "CAPTCHA Fallback (/shot → Drive)",
    },
    autofix: {
      subtitle: isAm
        ? "Blender error traceback እዚህ ይለጥፉ — Multi-Model Queue ኮዱን መርምሮ ያስተካክላል።"
        : "Paste a Blender bpy traceback — the Multi-Model Fallback Queue diagnoses and patches the script.",
      codeLabel: isAm ? "ስህተት ያለበት bpy ኮድ" : "Broken bpy Script",
      logLabel: isAm ? "Blender Error Traceback" : "Blender Error Traceback",
      loadSample: isAm ? "ናሙና ስህተት ጫን" : "Load Sample Error",
      loadActive: isAm ? "የአሁኑን scene.py ጫን" : "Load Active scene.py",
      runFix: isAm ? "Auto-Fix አስኪድ" : "Run Auto-Fix",
      fixing: isAm ? "በማስተካከል ላይ..." : "Patching script...",
      applyToDirector: isAm ? "በ Director ላይ ተግብር" : "Apply to Director",
    },
    bundle: {
      subtitle: isAm
        ? "100% Pure Python GitHub repo (ያለ HTML/UI) — .gitignore እና GitHub Actions YAML ከ multi-model input እና /stop ቁጥጥር ጋር።"
        : "100% Pure Python GitHub repo (zero HTML/UI) with strict .gitignore, multi-model workflow input, and /stop lifecycle control.",
      copyFile: isAm ? "ቅዳ" : "Copy",
      downloadFile: isAm ? "አውርድ" : "Download",
      filesCount: isAm ? "ፋይሎች" : "files",
    },
  };
}
