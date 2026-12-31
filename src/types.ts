export type Language = "am" | "en";

export type BridgeMode = "hybrid" | "playwright" | "drive-queue";
export type RenderEngine = "EEVEE" | "CYCLES";
export type AspectRatio = "9:16" | "16:9";
export type TtsEngine = "edge-tts" | "gemini-tts" | "kokoro";
export type WhisperModel = "base" | "small" | "medium" | "large-v3";

export type ActiveView =
  | "bundle"
  | "telegram"
  | "director"
  | "config"
  | "autofix";

export interface StudioConfig {
  /** Comma-separated list of model IDs for automatic fallback rotation */
  modelNames: string;
  bridgeMode: BridgeMode;
  driveFolderName: string;
  colabNotebookName: string;
  renderEngine: RenderEngine;
  aspectRatio: AspectRatio;
  fps: number;
  durationSeconds: number;
  ttsEngine: TtsEngine;
  whisperModel: WhisperModel;
  narrationLanguage: "Amharic" | "English";
  maxAutoFixRetries: number;
  telegramLimitMb: number;
  enableYoutubeDraftUpload: boolean;
  /** GitHub Actions max is 360 min; 350 leaves safe buffer for clean restart */
  githubWorkflowTimeoutMin: number;
  /** Auto-relaunch workflow before 6h GitHub limit unless user sends /stop */
  autoRestartWorkflow: boolean;
  pollIntervalSec: number;
}

export interface FallbackAttempt {
  model: string;
  ok: boolean;
  error?: string;
}

export interface ModelInfo {
  id: string;
  displayName: string;
  description: string;
  inputTokenLimit: number;
  outputTokenLimit: number;
}

export interface DirectorScene {
  sceneNumber: number;
  title: string;
  startSec: number;
  endSec: number;
  narration: string;
  visualDirection: string;
  cameraMove: string;
  captionOverlay: string;
}

export interface EditPlan {
  aspectRatio: string;
  resolution: string;
  fps: number;
  transitions: string[];
  subtitleStyle: string;
  musicMood: string;
  ffmpegCommandHint: string;
  estimatedFileSizeMb: number;
  deliveryChannel: string;
}

export interface DirectorPlan {
  title: string;
  hook: string;
  estimatedRenderMinutes: number;
  scenes: DirectorScene[];
  blenderScript: string;
  editPlan: EditPlan;
}

export interface DirectorResponse {
  modelUsed: string;
  attempts?: FallbackAttempt[];
  generatedAt: string;
  plan: DirectorPlan;
}

export interface AutoFixResult {
  rootCause: string;
  changesMade: string[];
  fixedCode: string;
}

export interface SavedProject {
  id: string;
  topic: string;
  createdAt: string;
  modelUsed: string;
  aspectRatio: AspectRatio;
  renderEngine: RenderEngine;
  durationSeconds: number;
  response: DirectorResponse;
}

export interface GeneratedFile {
  path: string;
  name: string;
  category: "github" | "clawreel" | "colab" | "config";
  language: "yaml" | "python" | "json" | "markdown" | "ipynb" | "text";
  descriptionAm: string;
  descriptionEn: string;
  content: string;
}
