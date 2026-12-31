import { DirectorResponse, GeneratedFile, StudioConfig } from "../types";
import { parseModelQueue } from "../i18n";

function getResolution(aspectRatio: StudioConfig["aspectRatio"]): { width: number; height: number } {
  return aspectRatio === "9:16"
    ? { width: 1080, height: 1920 }
    : { width: 1920, height: 1080 };
}

function buildGitignore(): string {
  return `# Secrets & Cookies (NEVER commit these — store in GitHub Actions Secrets)
cookies.json
*.cookies.json
bridge/cookies.json
.env
.env.*
secrets/
service_account*.json
*.pem
*.key

# Sample HTML / UI / Debug files ignored from GitHub
*.html
*.htm
sample*.html
preview*.html
dist/
build/
node_modules/

# Python runtime artifacts
__pycache__/
*.py[cod]
*$py.class
.venv/
venv/
.pytest_cache/

# Generated media, screenshots & runtime state
*.mp4
*.mov
*.mkv
*.mp3
*.wav
*.ass
*.srt
*.png
*.jpg
*.jpeg
*.webp
*.log
tmp/
/tmp/
render_output/
clawreel_state.json
.clawreel_stop
`;
}

function buildRequirementsTxt(): string {
  return `google-genai>=1.20.0
python-telegram-bot>=21.0
playwright>=1.48.0
google-api-python-client>=2.149.0
google-auth>=2.35.0
requests>=2.32.0
`;
}

function buildGithubWorkflow(config: StudioConfig): string {
  const defaultModels = parseModelQueue(config.modelNames).join(", ");
  return `name: ClawReel Bot (Telegram-Controlled)

on:
  workflow_dispatch:
    inputs:
      model_names:
        description: "Multiple Gemini Model IDs (comma-separated fallback queue)"
        required: true
        type: string
        default: "${defaultModels}"
      bridge_mode:
        description: "Colab bridge mode"
        required: true
        type: choice
        default: "${config.bridgeMode}"
        options:
          - hybrid
          - playwright
          - drive-queue
      auto_restart:
        description: "Keep bot alive across 6h GitHub limit until Telegram /stop"
        required: false
        type: boolean
        default: ${config.autoRestartWorkflow ? "true" : "false"}

permissions:
  contents: read
  actions: write

concurrency:
  group: clawreel-telegram-bot
  cancel-in-progress: false

jobs:
  clawreel-runner:
    runs-on: ubuntu-latest
    # GitHub Actions hard max is 360 min (6h); 350 leaves buffer for clean exit/relaunch
    timeout-minutes: ${config.githubWorkflowTimeoutMin}
    env:
      GEMINI_API_KEY: \${{ secrets.GEMINI_API_KEY }}
      TELEGRAM_BOT_TOKEN: \${{ secrets.TELEGRAM_BOT_TOKEN }}
      TELEGRAM_CHAT_ID: \${{ secrets.TELEGRAM_CHAT_ID }}
      COLAB_COOKIES_B64: \${{ secrets.COLAB_COOKIES_B64 }}
      COLAB_NOTEBOOK_URL: \${{ secrets.COLAB_NOTEBOOK_URL }}
      GOOGLE_DRIVE_FOLDER_ID: \${{ secrets.GOOGLE_DRIVE_FOLDER_ID }}
      GOOGLE_SERVICE_ACCOUNT_JSON: \${{ secrets.GOOGLE_SERVICE_ACCOUNT_JSON }}
      CLAWREEL_MODEL_NAMES: \${{ github.event.inputs.model_names }}
      CLAWREEL_BRIDGE_MODE: \${{ github.event.inputs.bridge_mode }}
      CLAWREEL_AUTO_RESTART: \${{ github.event.inputs.auto_restart }}
      CLAWREEL_RENDER_ENGINE: "${config.renderEngine}"
      CLAWREEL_ASPECT_RATIO: "${config.aspectRatio}"
      CLAWREEL_FPS: "${config.fps}"
      CLAWREEL_DURATION_SEC: "${config.durationSeconds}"
      CLAWREEL_TTS_ENGINE: "${config.ttsEngine}"
      CLAWREEL_WHISPER_MODEL: "${config.whisperModel}"
      CLAWREEL_NARRATION_LANG: "${config.narrationLanguage}"
      CLAWREEL_MAX_RETRIES: "${config.maxAutoFixRetries}"
      CLAWREEL_TELEGRAM_LIMIT_MB: "${config.telegramLimitMb}"
      CLAWREEL_DRIVE_FOLDER_NAME: "${config.driveFolderName}"
      CLAWREEL_NOTEBOOK_NAME: "${config.colabNotebookName}"
      CLAWREEL_POLL_INTERVAL_SEC: "${config.pollIntervalSec}"
      CLAWREEL_MAX_RUNTIME_MIN: "${Math.max(10, config.githubWorkflowTimeoutMin - 10)}"
      CLAWREEL_YT_DRAFT: "${config.enableYoutubeDraftUpload ? "true" : "false"}"

    steps:
      - name: Checkout ClawReel Python repository
        uses: actions/checkout@v4

      - name: Setup Python 3.11
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"
          cache: "pip"

      - name: Install Python packages
        run: |
          python -m pip install --upgrade pip
          pip install -r requirements.txt

      - name: Install Playwright Chromium for Colab Cookie Bridge
        if: \${{ github.event.inputs.bridge_mode != 'drive-queue' }}
        run: playwright install chromium --with-deps

      - name: Decode Colab cookies.json from GitHub Secret
        if: \${{ env.COLAB_COOKIES_B64 != '' }}
        run: |
          echo "$COLAB_COOKIES_B64" | base64 -d > cookies.json
          echo "cookies.json ready (gitignored)."

      - name: Run ClawReel Telegram Control Bot (stays live until /stop)
        id: bot
        run: |
          set +e
          python -m clawreel.bot
          CODE=$?
          echo "exit_code=$CODE" >> "$GITHUB_OUTPUT"
          if [ -f .clawreel_stop ]; then
            echo "stopped_by_user=true" >> "$GITHUB_OUTPUT"
          else
            echo "stopped_by_user=false" >> "$GITHUB_OUTPUT"
          fi
          exit 0

      - name: Auto-relaunch workflow if not stopped by user
        if: >
          always() &&
          github.event.inputs.auto_restart == 'true' &&
          steps.bot.outputs.stopped_by_user != 'true' &&
          steps.bot.outputs.exit_code == '42'
        env:
          GH_TOKEN: \${{ secrets.GITHUB_TOKEN }}
        run: |
          echo "6h window reached without /stop — relaunching ClawReel..."
          gh workflow run clawreel.yml \
            -f model_names="$CLAWREEL_MODEL_NAMES" \
            -f bridge_mode="$CLAWREEL_BRIDGE_MODE" \
            -f auto_restart="true"

      - name: Cleanup local secret files
        if: always()
        run: rm -f cookies.json .clawreel_stop
`;
}

function buildModelRouterPy(): string {
  return `"""ClawReel Multi-Model Fallback Router.

Takes multiple user-supplied model names (comma/newline separated).
Uses the first healthy model; whenever a model fails (429 quota, 404, 503,
empty response, invalid JSON, timeout), it automatically rotates to the next
model in the queue without stopping the GitHub Action.
"""

from __future__ import annotations

import json
import os
import re
from typing import Callable, TypeVar

from google import genai

T = TypeVar("T")

DEPRECATED_PREFIXES = ("gemini-1.5-", "gemini-2.0-")
DEPRECATED_EXACT = {"gemini-pro", "lyria-realtime-exp"}


def parse_model_names(raw: str) -> list[str]:
    parts = re.split(r"[\\n,;]+", raw or "")
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in parts:
        model_id = item.strip().removeprefix("models/").strip()
        if not model_id or model_id in seen:
            continue
        if model_id in DEPRECATED_EXACT or model_id.startswith(DEPRECATED_PREFIXES):
            continue
        seen.add(model_id)
        cleaned.append(model_id)
    return cleaned


class ModelRouter:
    def __init__(self, raw_models: str | None = None) -> None:
        raw = raw_models if raw_models is not None else os.environ.get("CLAWREEL_MODEL_NAMES", "")
        self.models: list[str] = parse_model_names(raw)
        self.active_index: int = 0
        self.stats: dict[str, dict] = {
            m: {"ok": 0, "fail": 0, "last_error": ""} for m in self.models
        }

    def set_models(self, raw_models: str) -> list[str]:
        parsed = parse_model_names(raw_models)
        if not parsed:
            raise ValueError("Provide at least one valid model ID.")
        self.models = parsed
        self.active_index = 0
        self.stats = {m: {"ok": 0, "fail": 0, "last_error": ""} for m in self.models}
        return self.models

    @property
    def current_model(self) -> str:
        if not self.models:
            return ""
        return self.models[self.active_index % len(self.models)]

    def _get_client(self) -> genai.Client:
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is missing from GitHub Actions Secrets.")
        return genai.Client(api_key=api_key)

    def run_json(
        self,
        prompt: str,
        on_fallback: Callable[[str, str, str], None] | None = None,
    ) -> tuple[str, dict]:
        if not self.models:
            raise RuntimeError(
                "No models configured. Trigger GitHub Actions with model_names or send /set_models m1, m2."
            )

        client = self._get_client()
        total = len(self.models)
        errors: list[str] = []

        for offset in range(total):
            idx = (self.active_index + offset) % total
            model_id = self.models[idx]
            try:
                response = client.models.generate_content(
                    model=model_id,
                    contents=prompt,
                    config={"response_mime_type": "application/json"},
                )
                text = (response.text or "").strip()
                if not text:
                    raise RuntimeError("Empty response from model.")
                data = json.loads(text)
                self.active_index = idx
                self.stats.setdefault(model_id, {"ok": 0, "fail": 0, "last_error": ""})
                self.stats[model_id]["ok"] += 1
                self.stats[model_id]["last_error"] = ""
                return model_id, data
            except Exception as exc:
                err_msg = str(exc)[:220]
                self.stats.setdefault(model_id, {"ok": 0, "fail": 0, "last_error": ""})
                self.stats[model_id]["fail"] += 1
                self.stats[model_id]["last_error"] = err_msg
                errors.append(f"{model_id}: {err_msg}")
                if offset + 1 < total and on_fallback:
                    next_model = self.models[(idx + 1) % total]
                    on_fallback(model_id, next_model, err_msg)

        raise RuntimeError(
            "All models in fallback queue failed:\\n" + "\\n".join(errors)
        )

    def status_report(self) -> str:
        if not self.models:
            return "Fallback queue is empty. Use /set_models model-1, model-2"
        lines = []
        for i, m in enumerate(self.models):
            marker = " (ACTIVE)" if i == (self.active_index % len(self.models)) else ""
            st = self.stats.get(m, {"ok": 0, "fail": 0, "last_error": ""})
            err = f" | last err: {st['last_error'][:60]}" if st["last_error"] else ""
            lines.append(f"{i + 1}. {m}{marker} — ok:{st['ok']} fail:{st['fail']}{err}")
        return "\\n".join(lines)
`;
}

function buildDirectorPy(config: StudioConfig): string {
  const { width, height } = getResolution(config.aspectRatio);
  return `"""ClawReel Director — Generates YouTube Script, Blender bpy code, and Edit Plan.

Uses ModelRouter so any failing Gemini model automatically rotates to the next
model supplied when launching the GitHub Actions workflow.
"""

from __future__ import annotations

import os
import requests
from typing import Callable

from clawreel.model_router import ModelRouter, DEPRECATED_EXACT, DEPRECATED_PREFIXES


def list_live_api_models() -> list[str]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing from GitHub Actions Secrets.")
    resp = requests.get(
        "https://generativelanguage.googleapis.com/v1beta/models?pageSize=100",
        headers={"x-goog-api-key": api_key},
        timeout=20,
    )
    resp.raise_for_status()
    models: list[str] = []
    for item in resp.json().get("models", []):
        model_id = item.get("name", "").removeprefix("models/")
        if model_id in DEPRECATED_EXACT or model_id.startswith(DEPRECATED_PREFIXES):
            continue
        if "generateContent" in item.get("supportedGenerationMethods", []):
            models.append(model_id)
    return sorted(models)


def generate_package(
    topic: str,
    router: ModelRouter,
    on_fallback: Callable[[str, str, str], None] | None = None,
) -> dict:
    duration_sec = int(os.environ.get("CLAWREEL_DURATION_SEC", "${config.durationSeconds}"))
    aspect_ratio = os.environ.get("CLAWREEL_ASPECT_RATIO", "${config.aspectRatio}")
    render_engine = os.environ.get("CLAWREEL_RENDER_ENGINE", "${config.renderEngine}")
    fps = int(os.environ.get("CLAWREEL_FPS", "${config.fps}"))
    tts_engine = os.environ.get("CLAWREEL_TTS_ENGINE", "${config.ttsEngine}")
    whisper_model = os.environ.get("CLAWREEL_WHISPER_MODEL", "${config.whisperModel}")
    narration_lang = os.environ.get("CLAWREEL_NARRATION_LANG", "${config.narrationLanguage}")

    width, height = (1080, 1920) if aspect_ratio == "9:16" else (${width}, ${height})
    if aspect_ratio == "16:9":
        width, height = (1920, 1080)
    total_frames = max(60, duration_sec * fps)

    prompt = f"""
You are ClawReel Director for a headless Blender 3D + faster-whisper + FFmpeg NVENC YouTube pipeline.
Create a complete JSON production package for:

Topic: {topic}
Narration Language: {narration_lang}
Duration: {duration_sec}s ({total_frames} frames @ {fps}fps)
Resolution: {width}x{height} ({aspect_ratio})
Render Engine: {render_engine}
TTS Engine: {tts_engine}
Whisper Model: {whisper_model}

Return JSON with keys:
- title (string)
- hook (string)
- estimatedRenderMinutes (number)
- scenes (array of {{sceneNumber, title, startSec, endSec, narration, visualDirection, cameraMove, captionOverlay}})
- blenderScript (self-contained headless Blender 4.x bpy Python script outputting /content/render_output/scene.mp4)
- editPlan ({{aspectRatio, resolution, fps, transitions, subtitleStyle, musicMood, ffmpegCommandHint, estimatedFileSizeMb, deliveryChannel}})
"""

    model_used, data = router.run_json(prompt, on_fallback=on_fallback)
    data["modelUsed"] = model_used
    data["topic"] = topic
    return data
`;
}

function buildAutofixPy(config: StudioConfig): string {
  return `"""ClawReel Smart Auto-Fix — Repairs failing Blender bpy scripts via ModelRouter."""

from __future__ import annotations

import os
from typing import Callable

from clawreel.model_router import ModelRouter

MAX_RETRIES = int(os.environ.get("CLAWREEL_MAX_RETRIES", "${config.maxAutoFixRetries}"))


def fix_blender_script(
    bpy_code: str,
    error_log: str,
    router: ModelRouter,
    on_fallback: Callable[[str, str, str], None] | None = None,
) -> tuple[str, dict]:
    prompt = f"""
You are ClawReel Smart Auto-Fix for headless Blender Python (bpy) scripts on Google Colab T4 GPU.
Diagnose the traceback and return a fixed Blender 3.6/4.x compatible Python script.

Return JSON:
{{
  "rootCause": "...",
  "changesMade": ["..."],
  "fixedCode": "...full patched python script..."
}}

SCRIPT:
\`\`\`python
{bpy_code}
\`\`\`

ERROR LOG:
\`\`\`
{error_log}
\`\`\`
"""
    return router.run_json(prompt, on_fallback=on_fallback)
`;
}

function buildColabCookieBridgePy(config: StudioConfig): string {
  return `"""ClawReel Playwright Cookie Bridge — Opens Google Colab using cookies.json.

Sends live screenshots via /shot or whenever Google presents reCAPTCHA/login,
and automatically hands off to Google Drive Queue (${config.driveFolderName}/)
if headless Colab asks for human verification.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

CAPTCHA_SIGNALS = (
    "recaptcha",
    "i'm not a robot",
    "verify it's you",
    "unusual traffic",
    "sign in to continue",
)


def open_colab_with_cookies(
    notebook_url: str | None = None,
    cookies_path: str = "cookies.json",
    trigger_run_all: bool = True,
    job_id: str = "",
    screenshot_path: str = "/tmp/clawreel_colab.png",
) -> dict:
    url = (notebook_url or os.environ.get("COLAB_NOTEBOOK_URL", "")).strip()
    if not url:
        return {"ok": False, "reason": "COLAB_NOTEBOOK_URL secret is not set.", "screenshot": ""}

    cookie_file = Path(cookies_path)
    if not cookie_file.exists():
        return {
            "ok": False,
            "reason": "cookies.json not found — configure COLAB_COOKIES_B64 in GitHub Secrets.",
            "screenshot": "",
        }

    cookies = json.loads(cookie_file.read_text(encoding="utf-8"))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        context.add_cookies(cookies)
        page = context.new_page()

        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            time.sleep(6)

            html_lower = page.content().lower()
            for signal in CAPTCHA_SIGNALS:
                if signal in html_lower:
                    page.screenshot(path=screenshot_path, full_page=False)
                    browser.close()
                    return {
                        "ok": False,
                        "reason": f"Google verification detected ({signal})",
                        "screenshot": screenshot_path,
                    }

            if trigger_run_all:
                # Open Colab Run all shortcut (Ctrl+F9)
                page.keyboard.press("Control+F9")
                time.sleep(5)

            page.screenshot(path=screenshot_path, full_page=False)
            browser.close()
            return {
                "ok": True,
                "reason": (
                    f"Opened Colab via cookie & pressed Run all for {job_id}"
                    if trigger_run_all
                    else "Captured live Colab screenshot"
                ),
                "screenshot": screenshot_path,
            }
        except Exception as exc:
            try:
                page.screenshot(path=screenshot_path, full_page=False)
            except Exception:
                pass
            browser.close()
            return {"ok": False, "reason": str(exc), "screenshot": screenshot_path}
`;
}

function buildDriveQueuePy(config: StudioConfig): string {
  return `"""ClawReel Google Drive Queue (${config.driveFolderName}/).

Always enqueues jobs to Drive so Colab can pick them up reliably either from
the Playwright cookie launch OR from a 1-tap phone Chrome Run all backup.
"""

from __future__ import annotations

import io
import json
import os
import uuid
from datetime import datetime, timezone

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload

SCOPES = ["https://www.googleapis.com/auth/drive"]


class DriveQueue:
    def __init__(self, folder_id: str | None = None) -> None:
        self.folder_id = (folder_id or os.environ.get("GOOGLE_DRIVE_FOLDER_ID", "")).strip()
        if not self.folder_id:
            raise RuntimeError("GOOGLE_DRIVE_FOLDER_ID secret is missing.")
        creds_raw = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
        if not creds_raw:
            raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON secret is missing.")
        creds = service_account.Credentials.from_service_account_info(
            json.loads(creds_raw), scopes=SCOPES
        )
        self.drive = build("drive", "v3", credentials=creds, cache_discovery=False)

    def enqueue(self, package: dict) -> str:
        job_id = f"job_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        payload = {
            "job_id": job_id,
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "package": package,
            "max_retries": int(os.environ.get("CLAWREEL_MAX_RETRIES", "${config.maxAutoFixRetries}")),
        }
        buf = io.BytesIO(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
        media = MediaIoBaseUpload(buf, mimetype="application/json", resumable=False)
        self.drive.files().create(
            body={"name": f"{job_id}.json", "parents": [self.folder_id]},
            media_body=media,
            fields="id,name",
        ).execute()
        return job_id

    def get_status(self, job_id: str) -> dict:
        query = (
            f"'{self.folder_id}' in parents and name = '{job_id}_status.json' and trashed = false"
        )
        files = self.drive.files().list(q=query, fields="files(id,name)").execute().get("files", [])
        if not files:
            return {"job_id": job_id, "status": "waiting_for_colab_pickup"}

        buf = io.BytesIO()
        req = self.drive.files().get_media(fileId=files[0]["id"])
        dl = MediaIoBaseDownload(buf, req)
        done = False
        while not done:
            _, done = dl.next_chunk()
        return json.loads(buf.getvalue().decode("utf-8"))
`;
}

function buildBotPy(config: StudioConfig): string {
  return `"""ClawReel — 100% Telegram-Controlled GitHub Actions Bot (Pure Python).

Design guarantees:
- Only responds to the authorized TELEGRAM_CHAT_ID secret.
- Multiple model fallback queue supplied at GitHub Actions launch (model_names).
- Rotates automatically to the next model when one fails.
- Opens Google Colab using Playwright + cookies.json (with Drive Queue fallback).
- Stays running continuously until the user sends /stop in Telegram.
  (Exits with code 42 when reaching the 350m GitHub Actions limit so the
   workflow auto-relaunches seamlessly if auto_restart is true.)
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from clawreel.colab_cookie_bridge import open_colab_with_cookies
from clawreel.director import generate_package, list_live_api_models
from clawreel.drive_queue import DriveQueue
from clawreel.model_router import ModelRouter

STOP_FLAG = Path(".clawreel_stop")
STATE_FILE = Path("clawreel_state.json")

AUTHORIZED_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
BRIDGE_MODE = os.environ.get("CLAWREEL_BRIDGE_MODE", "${config.bridgeMode}")
LIMIT_MB = int(os.environ.get("CLAWREEL_TELEGRAM_LIMIT_MB", "${config.telegramLimitMb}"))
MAX_RUNTIME_SEC = int(os.environ.get("CLAWREEL_MAX_RUNTIME_MIN", "${Math.max(10, config.githubWorkflowTimeoutMin - 10)}")) * 60
START_TIME = time.monotonic()

router = ModelRouter()
pending_package: dict | None = None
last_job_id: str | None = None
stop_event = asyncio.Event()
exit_code = 0


def is_authorized(update: Update) -> bool:
    if not AUTHORIZED_CHAT_ID:
        return True
    chat = update.effective_chat
    return bool(chat and str(chat.id) == AUTHORIZED_CHAT_ID)


def uptime_text() -> str:
    elapsed = int(time.monotonic() - START_TIME)
    mins, secs = divmod(elapsed, 60)
    hrs, mins = divmod(mins, 60)
    return f"{hrs}h {mins}m {secs}s"


def save_state() -> None:
    STATE_FILE.write_text(
        json.dumps(
            {
                "models": router.models,
                "active_model": router.current_model,
                "last_job_id": last_job_id,
            },
            indent=2,
        ),
        encoding="utf-8",
    )


async def send_screenshot(update: Update, path: str, caption: str) -> None:
    if path and Path(path).exists():
        with open(path, "rb") as img:
            await update.message.reply_photo(photo=img, caption=caption[:1000])
    else:
        await update.message.reply_text(caption)


async def cmd_start(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        return
    await update.message.reply_text(
        "ClawReel is ONLINE on GitHub Actions (100% Python).\\n\\n"
        f"Active Model: {router.current_model or 'None'}\\n"
        f"Fallback Queue: {', '.join(router.models) or 'Empty'}\\n"
        f"Bridge Mode: {BRIDGE_MODE}\\n"
        f"Uptime: {uptime_text()}\\n\\n"
        "Commands:\\n"
        "/models — Show fallback queue & health\\n"
        "/api_models — List live Gemini API models\\n"
        "/set_models m1, m2 — Replace fallback model list\\n"
        "/run — Launch Colab via cookie & dispatch job\\n"
        "/shot — Take live Google Colab screenshot\\n"
        "/status — Check active job & uptime\\n"
        "/stop — Stop this GitHub Action NOW\\n\\n"
        "Or send any YouTube video topic directly."
    )


async def cmd_models(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        return
    await update.message.reply_text("ClawReel Model Fallback Queue:\\n" + router.status_report())


async def cmd_api_models(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        return
    try:
        models = list_live_api_models()
        lines = [f"- {m}" for m in models[:45]]
        await update.message.reply_text(
            "Live Gemini API Models:\\n" + "\\n".join(lines) + "\\n\\nSet queue with:\\n/set_models m1, m2, m3"
        )
    except Exception as exc:
        await update.message.reply_text(f"Failed to list models: {exc}")


async def cmd_set_models(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        return
    raw = " ".join(ctx.args)
    try:
        updated = router.set_models(raw)
        save_state()
        await update.message.reply_text(
            f"Updated fallback queue ({len(updated)} models):\\n" + router.status_report()
        )
    except Exception as exc:
        await update.message.reply_text(str(exc))


async def cmd_shot(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        return
    await update.message.reply_text("Opening Google Colab via cookie for live screenshot...")
    res = await asyncio.to_thread(open_colab_with_cookies, None, "cookies.json", False, "")
    await send_screenshot(update, res.get("screenshot", ""), res.get("reason", "Screenshot finished"))


async def cmd_status(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        return
    job_info = "No job dispatched yet."
    if last_job_id:
        try:
            q = DriveQueue()
            job_info = json.dumps(q.get_status(last_job_id), indent=2)
        except Exception as exc:
            job_info = f"Job {last_job_id} (Drive status error: {exc})"
    await update.message.reply_text(
        f"ClawReel Status\\n"
        f"Uptime: {uptime_text()}\\n"
        f"Bridge: {BRIDGE_MODE}\\n"
        f"Models:\\n{router.status_report()}\\n\\n"
        f"Last Job:\\n{job_info}"
    )


async def cmd_run(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global last_job_id
    if not is_authorized(update):
        return
    if not pending_package:
        await update.message.reply_text("No prepared package yet. Send a YouTube topic first.")
        return

    try:
        q = DriveQueue()
        last_job_id = q.enqueue(pending_package)
        save_state()
        await update.message.reply_text(
            f"Job {last_job_id} uploaded to Drive (${config.driveFolderName}/)."
        )
    except Exception as exc:
        await update.message.reply_text(f"Drive enqueue warning: {exc}")

    if BRIDGE_MODE in ("hybrid", "playwright"):
        await update.message.reply_text("Opening Google Colab via Playwright + cookies.json...")
        res = await asyncio.to_thread(
            open_colab_with_cookies, None, "cookies.json", True, last_job_id or ""
        )
        await send_screenshot(update, res.get("screenshot", ""), res.get("reason", ""))
        if not res.get("ok"):
            await update.message.reply_text(
                "Falling back to Drive Queue backup: open ${config.colabNotebookName} on Chrome/Phone and tap Run all once."
            )
    else:
        await update.message.reply_text(
            "Drive Queue ready. Open ${config.colabNotebookName} on Chrome/Phone and tap Run all once."
        )


async def cmd_stop(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global exit_code
    if not is_authorized(update):
        return
    STOP_FLAG.write_text("stopped_by_user", encoding="utf-8")
    exit_code = 0
    await update.message.reply_text(
        f"Stopping ClawReel GitHub Action cleanly (uptime was {uptime_text()}). Auto-restart disabled."
    )
    stop_event.set()


async def handle_topic(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global pending_package
    if not is_authorized(update) or not update.message or not update.message.text:
        return
    topic = update.message.text.strip()
    if not topic:
        return

    await update.message.reply_text(
        f"Generating Script + Blender bpy + Edit Plan (starting with {router.current_model or 'none'})..."
    )
    fallback_notes: list[str] = []

    def on_fallback(failed: str, nxt: str, err: str) -> None:
        fallback_notes.append(f"Rotated: {failed} failed ({err[:90]}) -> trying {nxt}")

    try:
        pkg = await asyncio.to_thread(generate_package, topic, router, on_fallback)
        pending_package = pkg
        note_block = ("\\n" + "\\n".join(fallback_notes) + "\\n") if fallback_notes else ""
        await update.message.reply_text(
            f"{note_block}"
            f"Ready: {pkg['title']}\\n"
            f"Model used: {pkg['modelUsed']}\\n"
            f"Scenes: {len(pkg['scenes'])} | Est. render: {pkg['estimatedRenderMinutes']} min\\n"
            f"Output: {pkg['editPlan']['resolution']} @ {pkg['editPlan']['fps']}fps ({pkg['editPlan']['aspectRatio']})\\n\\n"
            "Reply /run to open Colab via cookie and start rendering."
        )
    except Exception as exc:
        await update.message.reply_text(f"Generation failed across all models:\\n{exc}")


async def runtime_watchdog(app: Application) -> None:
    global exit_code
    while not stop_event.is_set():
        await asyncio.sleep(20)
        if time.monotonic() - START_TIME >= MAX_RUNTIME_SEC:
            exit_code = 42  # Signals workflow to auto-relaunch if auto_restart == true
            if AUTHORIZED_CHAT_ID:
                try:
                    await app.bot.send_message(
                        chat_id=AUTHORIZED_CHAT_ID,
                        text="6h GitHub Actions window reached — handing off cleanly to next ClawReel run...",
                    )
                except Exception:
                    pass
            stop_event.set()


async def main() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        print("TELEGRAM_BOT_TOKEN is missing from GitHub Actions Secrets.", file=sys.stderr)
        sys.exit(1)

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_start))
    app.add_handler(CommandHandler("models", cmd_models))
    app.add_handler(CommandHandler("api_models", cmd_api_models))
    app.add_handler(CommandHandler("set_models", cmd_set_models))
    app.add_handler(CommandHandler("run", cmd_run))
    app.add_handler(CommandHandler("shot", cmd_shot))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("stop", cmd_stop))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_topic))

    await app.initialize()
    await app.start()
    await app.updater.start_polling(drop_pending_updates=True)

    if AUTHORIZED_CHAT_ID:
        try:
            await app.bot.send_message(
                chat_id=AUTHORIZED_CHAT_ID,
                text=(
                    "ClawReel started on GitHub Actions.\\n"
                    f"Models: {', '.join(router.models) or 'None set'}\\n"
                    "Send /stop whenever you want to shut it down."
                ),
            )
        except Exception:
            pass

    watchdog = asyncio.create_task(runtime_watchdog(app))
    await stop_event.wait()
    watchdog.cancel()

    await app.updater.stop()
    await app.stop()
    await app.shutdown()
    sys.exit(exit_code)


if __name__ == "__main__":
    asyncio.run(main())
`;
}

function buildRenderEnginePy(config: StudioConfig): string {
  const { width, height } = getResolution(config.aspectRatio);
  return `"""ClawReel Google Colab T4 GPU Render Engine (Pure Python).

Runs: Blender 3D (${config.renderEngine}) with Multi-Model Auto-Fix -> TTS ->
faster-whisper (${config.whisperModel}) .ass subtitles -> FFmpeg NVENC.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from clawreel.autofix import fix_blender_script
from clawreel.model_router import ModelRouter

WORK_DIR = Path("/content/clawreel_job")
OUTPUT_DIR = Path("/content/render_output")
DRIVE_QUEUE_DIR = Path("/content/drive/MyDrive/${config.driveFolderName}")


def render_blender_with_autofix(
    scene_py: Path,
    router: ModelRouter,
    max_retries: int = ${config.maxAutoFixRetries},
) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    video_out = OUTPUT_DIR / "scene.mp4"

    for attempt in range(1, max_retries + 1):
        print(f"[ClawReel Blender] Attempt {attempt}/{max_retries}")
        proc = subprocess.run(
            ["blender", "--background", "--python-exit-code", "1", "--python", str(scene_py)],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0 and video_out.exists():
            return video_out

        err_log = (proc.stderr or "") + "\\n" + (proc.stdout or "")
        if attempt < max_retries and router.models and os.environ.get("GEMINI_API_KEY"):
            model_used, fixed = fix_blender_script(
                scene_py.read_text(encoding="utf-8"), err_log[-3000:], router
            )
            print(f"[Auto-Fix via {model_used}] {fixed.get('rootCause')}")
            scene_py.write_text(fixed["fixedCode"], encoding="utf-8")
        else:
            raise RuntimeError(f"Blender failed after {attempt} attempts:\\n{err_log[-1000:]}")

    return video_out


def synthesize_tts(text: str, out_mp3: Path) -> Path:
    voice = "am-ET-MekdesNeural" if "${config.narrationLanguage}" == "Amharic" else "en-US-AndrewNeural"
    subprocess.run(
        ["edge-tts", "--voice", voice, "--text", text, "--write-media", str(out_mp3)],
        check=True,
    )
    return out_mp3


def build_whisper_subtitles(audio_path: Path, ass_out: Path) -> Path:
    from faster_whisper import WhisperModel

    model = WhisperModel("${config.whisperModel}", device="cuda", compute_type="float16")
    segments, _ = model.transcribe(str(audio_path), word_timestamps=True)

    header = """[Script Info]
ScriptType: v4.00+
PlayResX: ${width}
PlayResY: ${height}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Noto Sans Ethiopic,58,&H00FFFFFF,&H0000BFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,4,2,2,40,40,140,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    def ts(sec: float) -> str:
        h = int(sec // 3600)
        m = int((sec % 3600) // 60)
        s = sec % 60
        return f"{h}:{m:02d}:{s:05.2f}"

    lines = [header]
    for seg in segments:
        txt = seg.text.strip().replace("\\n", " ")
        lines.append(f"Dialogue: 0,{ts(seg.start)},{ts(seg.end)},Default,,0,0,0,,{txt}")

    ass_out.write_text("\\n".join(lines), encoding="utf-8")
    return ass_out


def composite_nvenc(scene_mp4: Path, voice_mp3: Path, ass_path: Path, out_mp4: Path) -> Path:
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", str(scene_mp4),
            "-i", str(voice_mp3),
            "-vf", f"ass={ass_path}",
            "-c:v", "h264_nvenc",
            "-preset", "p5",
            "-cq", "21",
            "-c:a", "aac",
            "-b:a", "192k",
            "-shortest",
            str(out_mp4),
        ],
        check=True,
    )
    return out_mp4


def process_job(job_path: Path) -> dict:
    job = json.loads(job_path.read_text(encoding="utf-8"))
    pkg = job["package"]
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    scene_py = WORK_DIR / "scene.py"
    scene_py.write_text(pkg["blenderScript"], encoding="utf-8")

    router = ModelRouter(os.environ.get("CLAWREEL_MODEL_NAMES", pkg.get("modelUsed", "")))
    scene_mp4 = render_blender_with_autofix(scene_py, router)
    narration = " ".join(s["narration"] for s in pkg.get("scenes", []))
    voice_mp3 = synthesize_tts(narration, WORK_DIR / "voice.mp3")
    ass_path = build_whisper_subtitles(voice_mp3, WORK_DIR / "subs.ass")
    final_mp4 = composite_nvenc(scene_mp4, voice_mp3, ass_path, OUTPUT_DIR / f"{job['job_id']}_final.mp4")

    size_mb = round(final_mp4.stat().st_size / (1024 * 1024), 2)
    result = {
        "job_id": job["job_id"],
        "status": "completed",
        "size_mb": size_mb,
        "final_path": str(final_mp4),
        "youtube_draft_enabled": ${config.enableYoutubeDraftUpload ? "True" : "False"},
    }
    (DRIVE_QUEUE_DIR / f"{job['job_id']}_status.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return result
`;
}

function buildColabNotebook(config: StudioConfig): string {
  const notebook = {
    nbformat: 4,
    nbformat_minor: 5,
    metadata: {
      colab: { name: config.colabNotebookName, provenance: [], gpuType: "T4" },
      kernelspec: { name: "python3", display_name: "Python 3" },
      accelerator: "GPU",
    },
    cells: [
      {
        cell_type: "markdown",
        metadata: {},
        source: [
          "# ClawReel — Master Render Notebook (Google Colab T4 GPU)\n",
          "\n",
          `Engine: \`${config.renderEngine}\` (${config.aspectRatio} @ ${config.fps}fps) | Drive Queue: \`${config.driveFolderName}/\`\n`,
        ],
      },
      {
        cell_type: "code",
        metadata: {},
        execution_count: null,
        outputs: [],
        source: ["!nvidia-smi\n"],
      },
      {
        cell_type: "code",
        metadata: {},
        execution_count: null,
        outputs: [],
        source: [
          "!apt-get -qq update && apt-get -qq install -y wget xz-utils ffmpeg fonts-noto-core\n",
          "!wget -q https://download.blender.org/release/Blender4.2/blender-4.2.0-linux-x64.tar.xz\n",
          "!tar -xf blender-4.2.0-linux-x64.tar.xz && mv blender-4.2.0-linux-x64 /usr/local/blender\n",
          "!ln -sf /usr/local/blender/blender /usr/local/bin/blender\n",
          "!pip -q install faster-whisper edge-tts google-genai requests\n",
          "!blender --version\n",
        ],
      },
      {
        cell_type: "code",
        metadata: {},
        execution_count: null,
        outputs: [],
        source: [
          "from google.colab import drive\n",
          "from pathlib import Path\n",
          "drive.mount('/content/drive')\n",
          `QUEUE_DIR = Path('/content/drive/MyDrive/${config.driveFolderName}')\n`,
          "QUEUE_DIR.mkdir(parents=True, exist_ok=True)\n",
          "print('ClawReel listening on:', QUEUE_DIR)\n",
        ],
      },
      {
        cell_type: "code",
        metadata: {},
        execution_count: null,
        outputs: [],
        source: [
          "import json, os, time\n",
          "try:\n",
          "    from google.colab import userdata\n",
          "    os.environ['GEMINI_API_KEY'] = userdata.get('GEMINI_API_KEY')\n",
          "except Exception:\n",
          "    print('Optional: set GEMINI_API_KEY in Colab Secrets for Blender Auto-Fix')\n",
          "\n",
          `POLL_INTERVAL = ${config.pollIntervalSec}\n`,
          "while True:\n",
          "    jobs = sorted(p for p in QUEUE_DIR.glob('job_*.json') if not p.name.endswith('_status.json'))\n",
          "    for job_file in jobs:\n",
          "        status_file = QUEUE_DIR / f'{job_file.stem}_status.json'\n",
          "        if status_file.exists():\n",
          "            continue\n",
          "        status_file.write_text(json.dumps({'job_id': job_file.stem, 'status': 'rendering'}))\n",
          "        try:\n",
          "            from colab.render_engine import process_job\n",
          "            print('Completed:', process_job(job_file))\n",
          "        except Exception as exc:\n",
          "            status_file.write_text(json.dumps({'job_id': job_file.stem, 'status': 'error', 'error': str(exc)}))\n",
          "    time.sleep(POLL_INTERVAL)\n",
        ],
      },
    ],
  };
  return JSON.stringify(notebook, null, 2);
}

function buildReadme(config: StudioConfig): string {
  const modelsDisplay = parseModelQueue(config.modelNames).join(", ") || "model-1, model-2, model-3";
  return `# ClawReel

100% Python, Telegram-controlled 3D video automation running on **GitHub Actions** + **Google Colab T4 GPU (Cookie Bridge + Drive Queue Backup)**.
No HTML/UI files are required in this repository (all sample HTML, cookies, and generated media are ignored via \`.gitignore\`).

## 1. Add GitHub Actions Secrets
Go to **Repo Settings → Secrets and variables → Actions** and add:
- \`GEMINI_API_KEY\` — Official Gemini API key
- \`TELEGRAM_BOT_TOKEN\` — From @BotFather
- \`TELEGRAM_CHAT_ID\` — Your numeric Telegram chat ID (locks bot access strictly to you)
- \`COLAB_COOKIES_B64\` — Base64 string of your exported Colab \`cookies.json\` (\`base64 -w0 cookies.json\`)
- \`COLAB_NOTEBOOK_URL\` — URL of \`${config.colabNotebookName}\` on Google Colab
- \`GOOGLE_DRIVE_FOLDER_ID\` — Drive folder ID for \`${config.driveFolderName}/\`
- \`GOOGLE_SERVICE_ACCOUNT_JSON\` — Google Service Account JSON with Drive folder access

## 2. Launch on GitHub Actions
1. Open the **Actions** tab → **ClawReel Bot (Telegram-Controlled)** → **Run workflow**.
2. Enter **multiple comma-separated model names** when prompted (e.g. \`${modelsDisplay}\`).
3. ClawReel starts using the first model; if any model fails (429/404/error), it automatically rotates to the next model in your queue and notifies you on Telegram.
4. Keep \`auto_restart: true\` to stay alive continuously across GitHub's 6-hour limit.
5. **It stops ONLY when you send \`/stop\` in Telegram.**

## 3. Telegram Commands
- \`/start\` — Status & command list
- \`/models\` — View active model & fallback queue health
- \`/api_models\` — Fetch live models from Gemini API
- \`/set_models m1, m2, m3\` — Replace fallback model queue live
- \`<any topic text>\` — Generate YouTube Script + Blender \`bpy\` + Edit Plan
- \`/run\` — Enqueue job + open Google Colab via Playwright cookie
- \`/shot\` — Capture live Google Colab screenshot
- \`/status\` — Check job state & bot uptime
- \`/stop\` — Cleanly stop the GitHub Action & disable auto-restart
`;
}

export function generateStudioBundle(
  config: StudioConfig,
  activeDirector?: DirectorResponse | null
): GeneratedFile[] {
  const files: GeneratedFile[] = [
    {
      path: ".github/workflows/clawreel.yml",
      name: "clawreel.yml",
      category: "github",
      language: "yaml",
      descriptionAm: "workflow_dispatch ላይ multiple model_names የሚጠይቅና /stop እስክትል የሚቆይ GitHub Action።",
      descriptionEn: "GitHub Actions workflow prompting for multiple model_names and staying live until /stop.",
      content: buildGithubWorkflow(config),
    },
    {
      path: ".gitignore",
      name: ".gitignore",
      category: "config",
      language: "text",
      descriptionAm: "sample HTML፣ cookies.json፣ .env፣ screenshots እና media ፋይሎችን GitHub ላይ እንዳይጫኑ ይዘጋል።",
      descriptionEn: "Ignores sample HTML, cookies, secrets, media outputs, and temp files.",
      content: buildGitignore(),
    },
    {
      path: "requirements.txt",
      name: "requirements.txt",
      category: "config",
      language: "text",
      descriptionAm: "የ Python 3.11 ፓኬጆች ዝርዝር።",
      descriptionEn: "Python dependencies installed on GitHub Actions.",
      content: buildRequirementsTxt(),
    },
    {
      path: "clawreel/__init__.py",
      name: "__init__.py",
      category: "clawreel",
      language: "python",
      descriptionAm: "ClawReel Python package marker።",
      descriptionEn: "ClawReel package initializer.",
      content: '"""ClawReel — Telegram-controlled Python 3D video pipeline."""\n',
    },
    {
      path: "clawreel/model_router.py",
      name: "model_router.py",
      category: "clawreel",
      language: "python",
      descriptionAm: "አንዱ ሞዴል እንቢ ሲል በራሱ ወደ ቀጣዩ የሚቀይር Multiple Model Fallback Router።",
      descriptionEn: "Automatic sequential multi-model fallback rotation engine.",
      content: buildModelRouterPy(),
    },
    {
      path: "clawreel/bot.py",
      name: "bot.py",
      category: "clawreel",
      language: "python",
      descriptionAm: "ሁሉንም ነገር ከ Telegram የሚቆጣጠር Bot (/models, /set_models, /run, /shot, /stop)።",
      descriptionEn: "Authorized Telegram controller running until user sends /stop.",
      content: buildBotPy(config),
    },
    {
      path: "clawreel/director.py",
      name: "director.py",
      category: "clawreel",
      language: "python",
      descriptionAm: "በ ModelRouter fallback Script + Blender bpy + Edit Plan የሚያዘጋጅ Director።",
      descriptionEn: "Generates scenes, bpy script, and edit plan via ModelRouter.",
      content: buildDirectorPy(config),
    },
    {
      path: "clawreel/autofix.py",
      name: "autofix.py",
      category: "clawreel",
      language: "python",
      descriptionAm: "Blender error ሲመጣ በ ModelRouter ኮዱን የሚያስተካክል Auto-Fix።",
      descriptionEn: "Repairs failing Blender bpy scripts using multi-model fallback.",
      content: buildAutofixPy(config),
    },
    {
      path: "clawreel/colab_cookie_bridge.py",
      name: "colab_cookie_bridge.py",
      category: "clawreel",
      language: "python",
      descriptionAm: "Google Colab-ን በ cookies.json ከፍቶ screenshot የሚልክ Playwright Bridge።",
      descriptionEn: "Playwright cookie runner opening Google Colab with CAPTCHA screenshot alerts.",
      content: buildColabCookieBridgePy(config),
    },
    {
      path: "clawreel/drive_queue.py",
      name: "drive_queue.py",
      category: "clawreel",
      language: "python",
      descriptionAm: "CAPTCHA ሲያጋጥም Backup ሆኖ የሚሠራ Google Drive Folder Queue።",
      descriptionEn: "Google Drive job queue backup for Anti-CAPTCHA reliability.",
      content: buildDriveQueuePy(config),
    },
    {
      path: `colab/${config.colabNotebookName}`,
      name: config.colabNotebookName,
      category: "colab",
      language: "ipynb",
      descriptionAm: "T4 GPU ላይ Blender + faster-whisper + FFmpeg የሚያስኬድ Master Notebook።",
      descriptionEn: "Google Colab T4 GPU Master Render Notebook (.ipynb).",
      content: buildColabNotebook(config),
    },
    {
      path: "colab/render_engine.py",
      name: "render_engine.py",
      category: "colab",
      language: "python",
      descriptionAm: "Blender Auto-Fix + TTS + faster-whisper + FFmpeg NVENC ሞጁል።",
      descriptionEn: "Modular T4 GPU render engine script.",
      content: buildRenderEnginePy(config),
    },
    {
      path: "README.md",
      name: "README.md",
      category: "config",
      language: "markdown",
      descriptionAm: "GitHub Secrets፣ cookie base64 እና የ /stop መመሪያ።",
      descriptionEn: "GitHub Secrets, cookies setup, multi-model launch, and /stop guide.",
      content: buildReadme(config),
    },
  ];

  if (activeDirector?.plan?.blenderScript) {
    files.splice(11, 0, {
      path: "colab/generated_scene.py",
      name: "generated_scene.py",
      category: "colab",
      language: "python",
      descriptionAm: "አሁን በ Director የተፈጠረው የመጨረሻው Blender 3D ኮድ።",
      descriptionEn: "Latest generated Blender bpy script.",
      content: activeDirector.plan.blenderScript,
    });
  }

  return files;
}
