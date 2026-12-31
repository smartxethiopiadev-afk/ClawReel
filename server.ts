import express from "express";
import path from "path";
import fs from "fs";
import dotenv from "dotenv";
import { GoogleGenAI } from "@google/genai";

dotenv.config();

const app = express();
app.use(express.json({ limit: "2mb" }));

const DEPRECATED_MODELS = new Set([
  "gemini-1.5-flash",
  "gemini-1.5-pro",
  "gemini-pro",
  "gemini-2.0-flash",
  "gemini-2.0-pro",
  "gemini-2.0-flash-thinking",
  "lyria-realtime-exp",
]);

function getGeminiClient(): GoogleGenAI {
  const apiKey = process.env.GEMINI_API_KEY;
  if (!apiKey) {
    throw new Error("GEMINI_API_KEY is not configured in server environment.");
  }
  return new GoogleGenAI({
    apiKey,
    httpOptions: { headers: { "User-Agent": "aistudio-build" } },
  });
}

function isDeprecatedModel(modelId: string): boolean {
  const normalized = modelId.replace(/^models\//, "").trim().toLowerCase();
  if (DEPRECATED_MODELS.has(normalized)) return true;
  if (normalized.startsWith("gemini-1.5-") || normalized.startsWith("gemini-2.0-")) {
    return true;
  }
  return false;
}

function parseModelList(modelNames?: unknown, fallbackSingle?: unknown): string[] {
  const rawList: string[] = [];
  if (Array.isArray(modelNames)) {
    for (const item of modelNames) {
      if (typeof item === "string") rawList.push(item);
    }
  } else if (typeof modelNames === "string") {
    rawList.push(...modelNames.split(/[\n,;]+/));
  }
  if (typeof fallbackSingle === "string" && fallbackSingle.trim()) {
    rawList.push(...fallbackSingle.split(/[\n,;]+/));
  }

  const seen = new Set<string>();
  const cleaned: string[] = [];
  for (const entry of rawList) {
    const id = entry.replace(/^models\//, "").trim();
    if (!id || seen.has(id)) continue;
    seen.add(id);
    cleaned.push(id);
  }
  return cleaned;
}

interface FallbackAttempt {
  model: string;
  ok: boolean;
  error?: string;
}

async function runWithModelFallback<T>(
  ai: GoogleGenAI,
  models: string[],
  execute: (modelId: string, client: GoogleGenAI) => Promise<T>
): Promise<{ modelUsed: string; result: T; attempts: FallbackAttempt[] }> {
  const attempts: FallbackAttempt[] = [];
  for (const modelId of models) {
    if (isDeprecatedModel(modelId)) {
      attempts.push({
        model: modelId,
        ok: false,
        error: "Deprecated model skipped automatically.",
      });
      continue;
    }
    try {
      const result = await execute(modelId, ai);
      attempts.push({ model: modelId, ok: true });
      return { modelUsed: modelId, result, attempts };
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      attempts.push({
        model: modelId,
        ok: false,
        error: message.slice(0, 260),
      });
    }
  }
  const summary = attempts.map((a) => `${a.model}: ${a.error}`).join(" | ");
  const error = new Error(`All models failed (${attempts.length}): ${summary}`);
  (error as Error & { attempts?: FallbackAttempt[] }).attempts = attempts;
  throw error;
}

app.get("/api/models", async (_req, res) => {
  const apiKey = process.env.GEMINI_API_KEY;
  if (!apiKey) {
    res.status(500).json({
      error: "GEMINI_API_KEY is not configured. Check your Settings > Secrets panel.",
    });
    return;
  }

  try {
    const response = await fetch(
      `https://generativelanguage.googleapis.com/v1beta/models?pageSize=100`,
      {
        headers: {
          "x-goog-api-key": apiKey,
          "User-Agent": "aistudio-build",
        },
      }
    );

    if (!response.ok) {
      const text = await response.text();
      res.status(response.status).json({
        error: `Failed to fetch Gemini models (${response.status}): ${text.slice(0, 300)}`,
      });
      return;
    }

    const data = (await response.json()) as {
      models?: Array<{
        name: string;
        displayName?: string;
        description?: string;
        supportedGenerationMethods?: string[];
        inputTokenLimit?: number;
        outputTokenLimit?: number;
      }>;
    };

    const models = (data.models ?? [])
      .filter((m) => {
        const id = m.name.replace(/^models\//, "");
        if (isDeprecatedModel(id)) return false;
        const methods = m.supportedGenerationMethods ?? [];
        return (
          methods.includes("generateContent") ||
          methods.includes("predict") ||
          id.startsWith("gemini-")
        );
      })
      .map((m) => ({
        id: m.name.replace(/^models\//, ""),
        displayName: m.displayName ?? m.name.replace(/^models\//, ""),
        description: m.description ?? "",
        inputTokenLimit: m.inputTokenLimit ?? 0,
        outputTokenLimit: m.outputTokenLimit ?? 0,
      }))
      .sort((a, b) => a.id.localeCompare(b.id));

    res.json({ models });
  } catch (err) {
    const message = err instanceof Error ? err.message : "Unknown error fetching models";
    res.status(500).json({ error: message });
  }
});

app.post("/api/director/generate", async (req, res) => {
  const {
    topic,
    modelId,
    modelNames,
    durationSeconds = 45,
    aspectRatio = "9:16",
    renderEngine = "EEVEE",
    fps = 30,
    ttsEngine = "edge-tts",
    whisperModel = "small",
    narrationLanguage = "Amharic",
  } = req.body ?? {};

  if (!topic || typeof topic !== "string" || !topic.trim()) {
    res.status(400).json({ error: "Please provide a video topic." });
    return;
  }

  const queue = parseModelList(modelNames, modelId);
  if (queue.length === 0) {
    res.status(400).json({
      error: "No model names provided. Enter one or more comma-separated Model IDs first.",
    });
    return;
  }

  const width = aspectRatio === "9:16" ? 1080 : 1920;
  const height = aspectRatio === "9:16" ? 1920 : 1080;
  const totalFrames = Math.max(60, Math.round(Number(durationSeconds) * Number(fps)));

  try {
    const ai = getGeminiClient();

    const systemInstruction = [
      "You are ClawReel Director — a senior technical director for automated 3D YouTube video production using Blender Python (bpy), faster-whisper subtitles, TTS voiceover, and FFmpeg NVENC.",
      "Always return valid JSON matching the exact schema requested.",
      `Write the video narration and scene titles in ${narrationLanguage === "Amharic" ? "clear, engaging Amharic (with natural technical terms where helpful)" : "clear, engaging English"}.`,
      `Write a clean, self-contained, headless-safe Blender Python (bpy) script compatible with Blender 4.x using render engine ${renderEngine === "CYCLES" ? "CYCLES (CUDA/GPU)" : "BLENDER_EEVEE_NEXT or BLENDER_EEVEE fallback"}.`,
      `The Blender script must clear the default scene, set resolution ${width}x${height} at ${fps}fps for ${totalFrames} frames, build genuine procedural 3D geometry/materials/lighting/camera keyframes relevant to the topic (never empty cube placeholders), handle API version differences safely with getattr/try-except where Blender 3.x vs 4.x differs, and render to /content/render_output/scene.mp4 or PNG sequence frames.`,
    ].join(" ");

    const userPrompt = [
      `Topic: ${topic.trim()}`,
      `Target Duration: ${durationSeconds} seconds (${totalFrames} frames at ${fps} fps)`,
      `Aspect Ratio: ${aspectRatio} (${width}x${height})`,
      `Render Engine: ${renderEngine}`,
      `TTS Engine: ${ttsEngine}`,
      `Whisper Model: ${whisperModel}`,
      "Generate: (1) structured YouTube scene script, (2) complete runnable Blender bpy Python script, and (3) detailed FFmpeg video edit & delivery plan.",
    ].join("\n");

    const { modelUsed, result, attempts } = await runWithModelFallback(
      ai,
      queue,
      async (cleanModel, client) => {
        const interaction = await client.interactions.create({
          model: cleanModel,
          system_instruction: systemInstruction,
          input: userPrompt,
          store: false,
          response_format: {
            type: "text",
            mime_type: "application/json",
            schema: {
              type: "object",
              properties: {
                title: { type: "string" },
                hook: { type: "string" },
                estimatedRenderMinutes: { type: "number" },
                scenes: {
                  type: "array",
                  items: {
                    type: "object",
                    properties: {
                      sceneNumber: { type: "integer" },
                      title: { type: "string" },
                      startSec: { type: "number" },
                      endSec: { type: "number" },
                      narration: { type: "string" },
                      visualDirection: { type: "string" },
                      cameraMove: { type: "string" },
                      captionOverlay: { type: "string" },
                    },
                    required: [
                      "sceneNumber",
                      "title",
                      "startSec",
                      "endSec",
                      "narration",
                      "visualDirection",
                      "cameraMove",
                      "captionOverlay",
                    ],
                  },
                },
                blenderScript: { type: "string" },
                editPlan: {
                  type: "object",
                  properties: {
                    aspectRatio: { type: "string" },
                    resolution: { type: "string" },
                    fps: { type: "integer" },
                    transitions: { type: "array", items: { type: "string" } },
                    subtitleStyle: { type: "string" },
                    musicMood: { type: "string" },
                    ffmpegCommandHint: { type: "string" },
                    estimatedFileSizeMb: { type: "number" },
                    deliveryChannel: { type: "string" },
                  },
                  required: [
                    "aspectRatio",
                    "resolution",
                    "fps",
                    "transitions",
                    "subtitleStyle",
                    "musicMood",
                    "ffmpegCommandHint",
                    "estimatedFileSizeMb",
                    "deliveryChannel",
                  ],
                },
              },
              required: [
                "title",
                "hook",
                "estimatedRenderMinutes",
                "scenes",
                "blenderScript",
                "editPlan",
              ],
            },
          },
        });

        const raw = interaction.output_text?.trim();
        if (!raw) {
          throw new Error("Model returned an empty response.");
        }
        return JSON.parse(raw);
      }
    );

    res.json({
      modelUsed,
      attempts,
      generatedAt: new Date().toISOString(),
      plan: result,
    });
  } catch (err) {
    const message = err instanceof Error ? err.message : "Failed to generate director package";
    const attempts = (err as Error & { attempts?: FallbackAttempt[] }).attempts ?? [];
    res.status(500).json({ error: message, attempts });
  }
});

app.post("/api/director/autofix", async (req, res) => {
  const { modelId, modelNames, blenderCode, errorLog } = req.body ?? {};

  const queue = parseModelList(modelNames, modelId);
  if (queue.length === 0) {
    res.status(400).json({
      error: "No model names provided. Enter one or more comma-separated Model IDs first.",
    });
    return;
  }

  if (!blenderCode || !errorLog) {
    res.status(400).json({ error: "Provide both the Blender bpy script and the error log." });
    return;
  }

  try {
    const ai = getGeminiClient();

    const { modelUsed, result, attempts } = await runWithModelFallback(
      ai,
      queue,
      async (cleanModel, client) => {
        const interaction = await client.interactions.create({
          model: cleanModel,
          system_instruction:
            "You are ClawReel Smart Auto-Fix for headless Blender Python (bpy) scripts running on Google Colab T4 GPUs. Diagnose the exact root cause from the traceback, fix the script cleanly for Blender 3.6/4.x compatibility without removing visual quality, and return valid JSON.",
          input: `Blender Python script:\n\`\`\`python\n${blenderCode}\n\`\`\`\n\nError traceback:\n\`\`\`\n${errorLog}\n\`\`\``,
          store: false,
          response_format: {
            type: "text",
            mime_type: "application/json",
            schema: {
              type: "object",
              properties: {
                rootCause: { type: "string" },
                changesMade: { type: "array", items: { type: "string" } },
                fixedCode: { type: "string" },
              },
              required: ["rootCause", "changesMade", "fixedCode"],
            },
          },
        });

        const raw = interaction.output_text?.trim();
        if (!raw) {
          throw new Error("Model returned an empty response.");
        }
        return JSON.parse(raw);
      }
    );

    res.json({
      modelUsed,
      attempts,
      result,
    });
  } catch (err) {
    const message = err instanceof Error ? err.message : "Auto-fix request failed";
    const attempts = (err as Error & { attempts?: FallbackAttempt[] }).attempts ?? [];
    res.status(500).json({ error: message, attempts });
  }
});

async function startServer() {
  const isProd = process.env.NODE_ENV === "production";
  const port = Number(process.env.PORT) || 3000;

  if (!isProd) {
    const { createServer: createViteServer } = await import("vite");
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: "spa",
    });
    app.use(vite.middlewares);
  } else {
    const distPath = path.resolve(process.cwd(), "dist");
    if (fs.existsSync(distPath)) {
      app.use(express.static(distPath));
      app.get("*", (_req, res) => {
        res.sendFile(path.join(distPath, "index.html"));
      });
    }
  }

  app.listen(port, "0.0.0.0", () => {
    console.log(`ClawReel Studio Builder server running on http://localhost:${port}`);
  });
}

startServer();
