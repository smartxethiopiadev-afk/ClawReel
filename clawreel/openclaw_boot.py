"""OpenClaw + ClawReel Supervisor & Zero-Downtime Launcher.

This script makes OpenClaw the REAL Telegram agent & orchestrator:
1. Verifies GitHub Secrets (never logs secret values!) & Telegram token via getMe.
2. Generates ~/.openclaw/openclaw.json with Gemini primary + fallback queue and Telegram channel.
3. Syncs skills/clawreel-video/SKILL.md + SOUL.md into OpenClaw's workspace so OpenClaw
   generates videos & triggers Colab/Drive renders via `python -u -m clawreel.cli ...`.
4. Runs `openclaw gateway run` headless with live log capture & clear error reporting to Telegram.
5. Watches GitHub every 30s for new pushes (hot-updates without stopping the GitHub Action;
   validates Python syntax with py_compile & rolls back automatically on typos).
6. Honors `.clawreel_stop` (clean exit 0, disables auto-restart) and 340m handoff (exit 42).
"""

from __future__ import annotations

import collections
import html
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import requests

from clawreel.model_router import get_gemini_api_keys, parse_model_names
from clawreel.telegram_ui import MAIN_KEYBOARD, register_telegram_menu

STOP_FLAG = Path(".clawreel_stop")
RELOAD_FLAG = Path(".clawreel_reload")
STATE_FILE = Path("clawreel_state.json")

OPENCLAW_HOME = Path.home() / ".openclaw"
OPENCLAW_CONFIG = OPENCLAW_HOME / "openclaw.json"
OPENCLAW_WORKSPACE = OPENCLAW_HOME / "workspace"

REPO_ROOT = Path.cwd().resolve()
SKILL_SRC = REPO_ROOT / "skills" / "clawreel-video" / "SKILL.md"
SKILL_DST = OPENCLAW_WORKSPACE / "skills" / "clawreel-video" / "SKILL.md"

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
GEMINI_KEYS = get_gemini_api_keys()
GEMINI_API_KEY = GEMINI_KEYS[0] if GEMINI_KEYS else os.environ.get("GEMINI_API_KEY", "").strip()
BRIDGE_MODE = os.environ.get("CLAWREEL_BRIDGE_MODE", "hybrid")
MAX_RUNTIME_SEC = int(os.environ.get("CLAWREEL_MAX_RUNTIME_MIN", "340")) * 60
UPDATE_CHECK_SEC = max(15, int(os.environ.get("CLAWREEL_UPDATE_CHECK_SEC", "30")))
AUTO_UPDATE_ENABLED = os.environ.get("CLAWREEL_AUTO_UPDATE", "true").lower() == "true"
GIT_BRANCH = os.environ.get("CLAWREEL_GIT_BRANCH", "").strip()

_env_start = os.environ.get("CLAWREEL_ACTION_START_EPOCH", "").strip()
ACTION_START_EPOCH = float(_env_start) if _env_start.isdigit() else time.time()

RELOAD_EXIT_CODE = 75
HANDOFF_EXIT_CODE = 42
FATAL_CONFIG_EXIT_CODE = 78

last_bad_sha: str | None = None
bot_username: str = ""
gateway_token: str = os.environ.get("OPENCLAW_GATEWAY_TOKEN") or secrets.token_hex(24)


def log(msg: str) -> None:
    print(f"[OpenClaw-Boot] {msg}", flush=True)


def esc(value: object) -> str:
    return html.escape(str(value), quote=False)


def format_files_html(files: list[str], limit: int = 8) -> str:
    if not files:
        return "  └ <code>updates</code>"
    shown = files[:limit]
    lines = [f"  ├ <code>{esc(f)}</code>" for f in shown[:-1]]
    lines.append(f"  └ <code>{esc(shown[-1])}</code>")
    extra = len(files) - len(shown)
    if extra > 0:
        lines.append(f"  <i>+ {extra} ተጨማሪ ፋይል</i>")
    return "\n".join(lines)


def run_cmd(args: list[str], timeout: int = 60, env: dict | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env)


def current_commit_short() -> str:
    try:
        res = run_cmd(["git", "rev-parse", "--short", "HEAD"], timeout=10)
        return res.stdout.strip() if res.returncode == 0 else "unknown"
    except Exception:
        return "unknown"


def detect_git_branch() -> str:
    if GIT_BRANCH:
        return GIT_BRANCH
    try:
        res = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], timeout=10)
        branch = res.stdout.strip()
        if branch and branch != "HEAD":
            return branch
    except Exception:
        pass
    return "main"


def uptime_text() -> str:
    elapsed = max(0, int(time.time() - ACTION_START_EPOCH))
    mins, secs = divmod(elapsed, 60)
    hrs, mins = divmod(mins, 60)
    return f"{hrs}h {mins}m {secs}s"


def active_models() -> list[str]:
    if STATE_FILE.exists():
        try:
            saved = json.loads(STATE_FILE.read_text(encoding="utf-8")).get("models")
            if isinstance(saved, list) and saved:
                return [str(m) for m in saved if m]
        except Exception:
            pass
    return parse_model_names(os.environ.get("CLAWREEL_MODEL_NAMES", ""))


def telegram_direct_send(text: str, html_mode: bool = True) -> tuple[bool, str]:
    """Direct Telegram Bot API notifier with crisp HTML cards (never swallows errors!)."""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False, "TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID missing"
    if not TELEGRAM_CHAT_ID.lstrip("-").isdigit():
        return False, "TELEGRAM_CHAT_ID must be numeric (not @username)"
    payload: dict = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text[:3900],
        "disable_web_page_preview": True,
        "reply_markup": MAIN_KEYBOARD,
    }
    if html_mode:
        payload["parse_mode"] = "HTML"
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            json=payload,
            timeout=20,
        )
        if resp.ok:
            return True, "ok"
        if html_mode and resp.status_code == 400:
            return telegram_direct_send(text, html_mode=False)
        return False, f"HTTP {resp.status_code}: {resp.text[:250]}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def notify_user(text: str, use_openclaw: bool = False) -> None:
    """Sends a formatted Telegram HTML card via Bot API (or plain text via OpenClaw CLI)."""
    if not use_openclaw:
        ok, detail = telegram_direct_send(text, html_mode=True)
        if ok:
            return
        log(f"TELEGRAM HTML NOTIFY WARNING: {detail}")

    if TELEGRAM_CHAT_ID and TELEGRAM_CHAT_ID.lstrip("-").isdigit():
        env = os.environ.copy()
        env["OPENCLAW_GATEWAY_TOKEN"] = gateway_token
        try:
            res = run_cmd(
                [
                    "openclaw", "message", "send",
                    "--channel", "telegram",
                    "--target", TELEGRAM_CHAT_ID,
                    "--message", text[:3900],
                ],
                timeout=30,
                env=env,
            )
            if res.returncode == 0:
                return
            log(f"openclaw message send warning (exit {res.returncode}): {(res.stderr or res.stdout).strip()[:220]}")
        except Exception as exc:
            log(f"openclaw message send exception: {exc}")

    ok, detail = telegram_direct_send(text, html_mode=True)
    if not ok:
        log(f"TELEGRAM NOTIFY FAILED: {detail}")


def verify_telegram_token() -> bool:
    global bot_username
    if not TELEGRAM_BOT_TOKEN:
        log("FATAL: TELEGRAM_BOT_TOKEN secret is MISSING!")
        return False
    try:
        resp = requests.get(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getMe", timeout=20)
        data = resp.json()
        if not resp.ok or not data.get("ok"):
            log(f"FATAL: TELEGRAM_BOT_TOKEN is INVALID! Response: {resp.text[:250]}")
            return False
        bot_username = data["result"].get("username", "")
        log(f"Telegram token VERIFIED! Connected as @{bot_username} (id={data['result'].get('id')})")
        ok_menu, menu_detail = register_telegram_menu(TELEGRAM_BOT_TOKEN)
        log(f"Telegram Menu commands registered: {ok_menu} ({menu_detail})")
        return True
    except Exception as exc:
        log(f"FATAL: Could not verify Telegram token: {type(exc).__name__}: {exc}")
        return False


def log_diagnostics() -> None:
    def flag(name: str) -> str:
        return "SET" if os.environ.get(name, "").strip() else "MISSING"

    models = active_models()
    chat_state = "MISSING"
    if TELEGRAM_CHAT_ID:
        chat_state = "SET (numeric)" if TELEGRAM_CHAT_ID.lstrip("-").isdigit() else "INVALID (must be numeric)"
    log("=== OpenClaw + ClawReel Startup Diagnostics ===")
    log(f"  Commit: {current_commit_short()} | Branch: {detect_git_branch()} | Auto-Update: {AUTO_UPDATE_ENABLED} ({UPDATE_CHECK_SEC}s)")
    log(f"  TELEGRAM_BOT_TOKEN: {flag('TELEGRAM_BOT_TOKEN')}")
    log(f"  TELEGRAM_CHAT_ID: {chat_state}")
    log(f"  GEMINI_API_KEYS: {len(get_gemini_api_keys())} key(s) loaded")
    log(f"  GROQ_API_KEY: {flag('GROQ_API_KEY')} | OPENROUTER_API_KEY: {flag('OPENROUTER_API_KEY')} | OPENAI_API_KEY: {flag('OPENAI_API_KEY')}")
    log(f"  HF_TOKEN (Thumbnails): {flag('HF_TOKEN')} | THUMBNAIL_API_KEY: {flag('THUMBNAIL_API_KEY')}")
    log(f"  COLAB_NOTEBOOK_URL: {flag('COLAB_NOTEBOOK_URL')}")
    log(f"  COLAB_COOKIES_JSON: {flag('COLAB_COOKIES_JSON')} | COLAB_COOKIES_B64: {flag('COLAB_COOKIES_B64')} (cookies.json: {'EXISTS' if Path('cookies.json').exists() else 'MISSING'})")
    log(f"  AISTUDIO_COOKIES_JSON: {flag('AISTUDIO_COOKIES_JSON')} | AISTUDIO_COOKIES_B64: {flag('AISTUDIO_COOKIES_B64')}")
    log(f"  GOOGLE_DRIVE_FOLDER_ID: {flag('GOOGLE_DRIVE_FOLDER_ID')}")
    log(f"  GOOGLE_SERVICE_ACCOUNT_JSON: {flag('GOOGLE_SERVICE_ACCOUNT_JSON')}")
    log(f"  Bridge Mode: {BRIDGE_MODE}")
    log(f"  Models ({len(models)}): {', '.join(models) or 'EMPTY'}")
    log("===============================================")


def write_openclaw_config_and_workspace() -> None:
    OPENCLAW_HOME.mkdir(parents=True, exist_ok=True)
    OPENCLAW_WORKSPACE.mkdir(parents=True, exist_ok=True)
    SKILL_DST.parent.mkdir(parents=True, exist_ok=True)

    models = active_models()
    if models:
        primary_model = f"google/{models[0]}"
        fallback_models = [f"google/{m}" for m in models[1:]]
    else:
        primary_model = ""
        fallback_models = []

    telegram_cfg: dict = {
        "enabled": True,
        "botToken": TELEGRAM_BOT_TOKEN,
        "groups": {"*": {"requireMention": True}},
    }
    if TELEGRAM_CHAT_ID and TELEGRAM_CHAT_ID.lstrip("-").isdigit():
        telegram_cfg["dmPolicy"] = "allowlist"
        telegram_cfg["allowFrom"] = [TELEGRAM_CHAT_ID]
    else:
        # Allow message so user can discover their numeric Chat ID instead of silent failure
        telegram_cfg["dmPolicy"] = "open"
        log("WARNING: TELEGRAM_CHAT_ID missing or non-numeric — using dmPolicy=open temporarily.")

    model_cfg: dict = {}
    if primary_model:
        model_cfg["primary"] = primary_model
    if fallback_models:
        model_cfg["fallbacks"] = fallback_models

    config: dict = {
        "gateway": {
            "mode": "local",
        },
        "agents": {
            "defaults": {
                "workspace": str(OPENCLAW_WORKSPACE),
                **({"model": model_cfg} if model_cfg else {}),
            }
        },
        "channels": {
            "telegram": telegram_cfg,
        },
    }

    if GEMINI_API_KEY:
        config["models"] = {
            "providers": {
                "google": {
                    "api": "google-generative-ai",
                    "apiKey": GEMINI_API_KEY,
                }
            }
        }

    OPENCLAW_CONFIG.write_text(json.dumps(config, indent=2), encoding="utf-8")
    os.chmod(OPENCLAW_CONFIG, 0o600)
    log(f"Wrote OpenClaw config to {OPENCLAW_CONFIG} (primary={primary_model or 'none'}, fallbacks={len(fallback_models)})")

    py_bin = sys.executable
    skills_root = REPO_ROOT / "skills"
    synced_skills: list[str] = []
    if skills_root.is_dir():
        for skill_md in sorted(skills_root.glob("*/SKILL.md")):
            dst = OPENCLAW_WORKSPACE / "skills" / skill_md.parent.name / "SKILL.md"
            dst.parent.mkdir(parents=True, exist_ok=True)
            skill_text = skill_md.read_text(encoding="utf-8").replace(
                "python -u -m clawreel.cli",
                f"{py_bin} -u -m clawreel.cli",
            )
            dst.write_text(skill_text, encoding="utf-8")
            synced_skills.append(skill_md.parent.name)
        log(f"Synced OpenClaw skills ({', '.join(synced_skills)}) (pinned Python={py_bin})")

    soul_text = f"""# ClawReel OpenClaw Agent (SOUL)

You are **ClawReel**, powered by **OpenClaw**, helping your creator automate 3D YouTube videos, YouTube podcast viral clipping, and AI thumbnails from Telegram.
- Always respond in friendly, clean, phone-friendly **Amharic** (keep commands/paths/model IDs/errors in English).
- Format every Telegram reply neatly with short sections, clean bullets (`├` / `└` or `•`), monospace backticks around filenames/paths/commands (so `.md` names never become fake hyperlinks), and a clear divider (`━━━━━━━━━━━━━━━━━━━━`) between header and details.
- Whenever ANY error happens (especially Colab / AI Studio / cookies / API quota), **never hide it** — show the exact error message, URL/console error if available, confirm screenshot was sent to Telegram, and give one clear next step.
- Repo root path is `{REPO_ROOT}`.
- Active Skills: `{', '.join(synced_skills) or 'clawreel-video'}`.
- **CRITICAL Telegram Button Mapping** (when the user taps a bottom Reply Keyboard button, act immediately):
  - `🎬 3D Video` -> ask the user briefly in Amharic what topic they want for the 3D animation (and run `run --topic "<topic>" --via-aistudio` once they reply)
  - `⚡ Colab Run all` or `/runall` -> run `{py_bin} -u -m clawreel.cli colab-run`
  - `📊 Status` or `/status` -> run `{py_bin} -u -m clawreel.cli status`
  - `🆕 AI New Chat` -> run `{py_bin} -u -m clawreel.cli aistudio-new`
  - `🔄 AI Reload` -> run `{py_bin} -u -m clawreel.cli aistudio-reload`
  - `📸 Screenshot` or `/shot` -> run `{py_bin} -u -m clawreel.cli shot` (or `aistudio-shot` if they asked for AI Studio)
  - `🎙 Voice Gen` -> ask the user for the text to turn into speech, then run `aistudio-voice --text "<text>"`
  - `🖼 Thumbnail` -> ask the user for the thumbnail idea, then run `thumbnail --prompt "<english_prompt>" --aspect 16:9`
  - `✂️ Podcast Clip` -> ask the user for the YouTube link, then run `clip --url "<url>"` (or `aistudio-video --url "<url>"`)
  - `🩺 Diag` or `/diag` -> run `{py_bin} -u -m clawreel.cli diag`
  - `🔄 Update` or `/update` -> run `{py_bin} -u -m clawreel.cli update`
  - `🛑 Stop` or `/stop` -> run `{py_bin} -u -m clawreel.cli stop`
- **CRITICAL**: Always run CLI commands using the exact Python 3.11 interpreter `{py_bin}` (NEVER `/usr/bin/python`):
  - Generate & Run 3D Video (API Brain -> AI Studio Cookies -> Colab): `{py_bin} -u -m clawreel.cli run --topic "<topic>" --via-aistudio`
  - Generate & Run 3D Video (Fast API direct): `{py_bin} -u -m clawreel.cli run --topic "<topic>"`
  - Generate only: `{py_bin} -u -m clawreel.cli generate --topic "<topic>" [--via-aistudio]`
  - Run pending: `{py_bin} -u -m clawreel.cli run`
  - Colab Run all: `{py_bin} -u -m clawreel.cli colab-run`
  - Screenshot: `{py_bin} -u -m clawreel.cli shot`
  - Podcast Viral Clipper (YouTube URL): `{py_bin} -u -m clawreel.cli clip --url "<youtube_url>" --count 3`
  - Podcast Clipper via AI Studio Cookie: `{py_bin} -u -m clawreel.cli clip --url "<youtube_url>" --use-cookie`
  - AI Studio Remote Account Manager (API=Brain, Cookies=Hands — saves Telegram user's mobile data!):
    - New Chat: `{py_bin} -u -m clawreel.cli aistudio-new`
    - Continue Chat: `{py_bin} -u -m clawreel.cli aistudio-chat --prompt "<crafted_prompt>"`
    - YouTube Link Analysis: `{py_bin} -u -m clawreel.cli aistudio-video --url "<youtube_url>" --prompt "<crafted_prompt>"`
    - Voice Generator (sends audio to Telegram): `{py_bin} -u -m clawreel.cli aistudio-voice --text "<text>"`
    - Image Generator (sends photo to Telegram): `{py_bin} -u -m clawreel.cli aistudio-image --prompt "<prompt>"`
    - Reload / Refresh: `{py_bin} -u -m clawreel.cli aistudio-reload`
    - Health Check: `{py_bin} -u -m clawreel.cli aistudio-health`
    - Screenshot: `{py_bin} -u -m clawreel.cli aistudio-shot`
  - Separate AI Thumbnail: `{py_bin} -u -m clawreel.cli thumbnail --prompt "<prompt>" --aspect 16:9`
  - Status: `{py_bin} -u -m clawreel.cli status`
  - Diagnostics: `{py_bin} -u -m clawreel.cli diag`
  - Models: `{py_bin} -u -m clawreel.cli models` / `api-models` / `set-models "m1, m2"`
  - Quality preset: `{py_bin} -u -m clawreel.cli quality fast-real` (`turbo` | `fast-real` | `ultra-real`)
  - Self-update: `{py_bin} -u -m clawreel.cli update`
  - Stop Action: `{py_bin} -u -m clawreel.cli stop`
"""
    (OPENCLAW_WORKSPACE / "SOUL.md").write_text(soul_text, encoding="utf-8")
    (OPENCLAW_WORKSPACE / "AGENTS.md").write_text(soul_text, encoding="utf-8")


def build_greeting_text(reloaded_from: str = "", changed_files: list[str] | None = None) -> str:
    models = active_models()
    quality = os.environ.get("CLAWREEL_QUALITY_PRESET", "fast-real")
    if reloaded_from:
        return (
            "✅ <b>OpenClaw + ClawReel ሳይቋረጥ ተዘምኗል!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🏷 <code>{esc(reloaded_from)}</code> → <code>{esc(current_commit_short())}</code>\n"
            f"📁 <b>የተቀየሩ ፋይሎች</b>\n{format_files_html(changed_files or [])}\n\n"
            f"🧠 <b>Model</b> · <code>{esc(models[0] if models else 'None')}</code>\n"
            f"⏱ <b>Uptime</b> · <code>{esc(uptime_text())}</code>"
        )
    auto_badge = f"ON ({UPDATE_CHECK_SEC}s)" if AUTO_UPDATE_ENABLED else "OFF"
    return (
        "🎬 <b>OpenClaw + ClawReel ዝግጁ ነው!</b>\n"
        "<i>ሰላም! እንኳን በደህና መጣህ 👋</i>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 <b>Bot</b> · <code>@{esc(bot_username or 'clawreel')}</code>\n"
        f"🏷 <b>Version</b> · <code>{esc(current_commit_short())}</code>\n"
        f"🧠 <b>Primary</b> · <code>{esc(models[0] if models else 'None')}</code>\n"
        f"🔀 <b>Fallbacks</b> · <code>{esc(', '.join(models[1:]) or 'None')}</code>\n"
        f"🎞 <b>Quality</b> · <code>{esc(quality)}</code>\n"
        f"🌉 <b>Bridge</b> · <code>{esc(BRIDGE_MODE)}</code>\n"
        f"🔄 <b>Auto-Update</b> · <code>{esc(auto_badge)}</code>\n"
        f"⏱ <b>Uptime</b> · <code>{esc(uptime_text())}</code>\n\n"
        "💬 <b>በቀጥታ ጻፍልኝ፦</b>\n"
        "  ├ «ስለ ኢትዮጵያ ታሪክ video ፍጠርና run አርግ»\n"
        "  ├ «status / diag አሳየኝ»\n"
        "  ├ «Colab screenshot አምጣ»\n"
        "  ├ «update አርግ»\n"
        "  └ «stop / አቁም»"
    )


def check_and_apply_git_update(force: bool = False) -> dict:
    global last_bad_sha
    if not Path(".git").exists():
        return {"updated": False, "reason": "Not a git repository."}

    branch = detect_git_branch()
    old_sha = current_commit_short()
    fetch = run_cmd(["git", "fetch", "origin", branch, "--quiet"], timeout=30)
    if fetch.returncode != 0:
        return {"updated": False, "reason": f"git fetch failed: {fetch.stderr.strip()[:160]}"}

    remote = run_cmd(["git", "rev-parse", "--short", f"origin/{branch}"], timeout=10)
    if remote.returncode != 0:
        return {"updated": False, "reason": "Could not resolve remote HEAD."}
    new_sha = remote.stdout.strip()
    if not new_sha or new_sha == old_sha:
        last_bad_sha = None
        return {"updated": False, "sha": old_sha, "branch": branch}
    if not force and last_bad_sha == new_sha:
        return {"updated": False, "sha": old_sha, "branch": branch}

    diff = run_cmd(["git", "diff", "--name-only", "HEAD", f"origin/{branch}"], timeout=15)
    changed_files = [line.strip() for line in diff.stdout.splitlines() if line.strip()]

    reset = run_cmd(["git", "reset", "--hard", f"origin/{branch}"], timeout=30)
    if reset.returncode != 0:
        return {"updated": False, "reason": f"git reset failed: {reset.stderr.strip()[:160]}"}

    py_files = [f for f in changed_files if f.endswith(".py") and Path(f).exists()]
    if py_files:
        chk = run_cmd([sys.executable, "-m", "py_compile", *py_files], timeout=20)
        if chk.returncode != 0:
            last_bad_sha = new_sha
            run_cmd(["git", "reset", "--hard", old_sha], timeout=20)
            return {
                "updated": False,
                "error": f"Syntax error in {new_sha} — rolled back to {old_sha}:\n{chk.stderr.strip()[:350]}",
            }

    last_bad_sha = None
    if "requirements.txt" in changed_files:
        run_cmd([sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"], timeout=180)

    return {
        "updated": True,
        "branch": branch,
        "old_sha": old_sha,
        "new_sha": new_sha,
        "changed_files": changed_files,
    }


def stop_process(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run_openclaw_gateway_loop() -> int:
    if not shutil.which("openclaw"):
        log("FATAL: `openclaw` CLI is not installed in PATH!")
        notify_user(
            "❌ OpenClaw Error: `openclaw` CLI አልተጫነም። Workflow-ኡ ላይ Node.js 24 + `npm install -g openclaw` step አረጋግጥ።",
            use_openclaw=False,
        )
        return FATAL_CONFIG_EXIT_CODE

    ver = run_cmd(["openclaw", "--version"], timeout=15)
    log(f"OpenClaw CLI version: {(ver.stdout or ver.stderr).strip()}")

    if not verify_telegram_token():
        return FATAL_CONFIG_EXIT_CODE

    if not GEMINI_API_KEY:
        log("WARNING: GEMINI_API_KEY secret is MISSING — OpenClaw won't be able to answer with Gemini until added.")

    log_diagnostics()
    write_openclaw_config_and_workspace()

    reloaded_from = ""
    reloaded_files: list[str] = []
    if RELOAD_FLAG.exists():
        try:
            info = json.loads(RELOAD_FLAG.read_text(encoding="utf-8"))
            reloaded_from = str(info.get("old_sha", ""))
            reloaded_files = info.get("changed_files", [])
        except Exception:
            pass
        RELOAD_FLAG.unlink(missing_ok=True)

    env = os.environ.copy()
    py_dir = str(Path(sys.executable).resolve().parent)
    env["PATH"] = f"{py_dir}:{env.get('PATH', '')}"
    env["CLAWREEL_PYTHON"] = sys.executable
    env["OPENCLAW_HEADLESS"] = "true"
    env["OPENCLAW_GATEWAY_TOKEN"] = gateway_token
    env["PYTHONUNBUFFERED"] = "1"
    env["CLAWREEL_ACTION_START_EPOCH"] = str(int(ACTION_START_EPOCH))

    log("Starting OpenClaw Gateway (`openclaw gateway run`)...")
    proc = subprocess.Popen(
        ["openclaw", "gateway", "run"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=env,
    )

    recent_lines: collections.deque[str] = collections.deque(maxlen=60)
    greeting_sent = False
    boot_time = time.time()
    last_update_check = time.time()

    # Non-blocking line reader via selector thread
    import threading
    import queue

    line_q: queue.Queue[str] = queue.Queue()

    def reader() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            line_q.put(line)

    t = threading.Thread(target=reader, daemon=True)
    t.start()

    def handle_sigterm(_signum: int, _frame: object) -> None:
        stop_process(proc)
        sys.exit(0)

    signal.signal(signal.SIGTERM, handle_sigterm)

    while True:
        # Drain live OpenClaw logs to GitHub Actions stdout
        while True:
            try:
                line = line_q.get_nowait()
            except queue.Empty:
                break
            recent_lines.append(line.rstrip())
            print(f"[OpenClaw] {line.rstrip()}", flush=True)

        # Send warm greeting shortly after gateway starts successfully
        if not greeting_sent and time.time() - boot_time >= 8 and proc.poll() is None:
            greeting_sent = True
            notify_user(build_greeting_text(reloaded_from, reloaded_files), use_openclaw=False)

        # Clean stop requested via OpenClaw / Telegram (`clawreel.cli stop`)
        if STOP_FLAG.exists():
            log("STOP flag detected — shutting down OpenClaw Gateway cleanly.")
            stop_process(proc)
            notify_user(
                "👋 <b>ደህና ሁን!</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "OpenClaw + ClawReel GitHub Action በንጽሕና ቆሟል።\n"
                f"⏱ <b>Total Uptime</b> · <code>{esc(uptime_text())}</code>\n"
                "🔒 Auto-restart ተዘግቷል።",
                use_openclaw=False,
            )
            return 0

        # Manual update requested via OpenClaw (`clawreel.cli update`)
        if RELOAD_FLAG.exists():
            log("Hot reload flag detected from CLI update — refreshing OpenClaw in-place...")
            stop_process(proc)
            return RELOAD_EXIT_CODE

        # 340m GitHub Actions limit — hand off smoothly
        if time.time() - ACTION_START_EPOCH >= MAX_RUNTIME_SEC:
            log("340m runtime limit reached — handing off to fresh GitHub Action run.")
            notify_user(
                "⏳ <b>የ 6 ሰዓት GitHub ገደብ ደርሷል</b>\n"
                "<i>OpenClaw ሳይቋረጥ ወደ አዲስ run እያስተላለፍኩ ነው...</i>",
                use_openclaw=False,
            )
            stop_process(proc)
            return HANDOFF_EXIT_CODE

        # Automatic GitHub hot-update poll
        if AUTO_UPDATE_ENABLED and time.time() - last_update_check >= UPDATE_CHECK_SEC:
            last_update_check = time.time()
            try:
                res = check_and_apply_git_update(force=False)
                if res.get("error"):
                    log(f"Auto-Update rollback: {res['error']}")
                    notify_user(f"⚠️ <b>Auto-Update Rollback</b>\n<pre>{esc(res['error'])}</pre>", use_openclaw=False)
                elif res.get("updated"):
                    changed = res.get("changed_files", [])
                    log(f"New GitHub commit applied: {res['old_sha']} -> {res['new_sha']} ({changed})")
                    write_openclaw_config_and_workspace()
                    if any(f.endswith("openclaw_boot.py") or f == "requirements.txt" for f in changed):
                        RELOAD_FLAG.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
                        stop_process(proc)
                        return RELOAD_EXIT_CODE
                    notify_user(build_greeting_text(res["old_sha"], changed), use_openclaw=False)
            except Exception as exc:
                log(f"Auto-Update check warning: {exc}")

        # Check if OpenClaw Gateway exited unexpectedly
        rc = proc.poll()
        if rc is not None:
            # Drain remaining buffered lines
            time.sleep(0.3)
            while not line_q.empty():
                ln = line_q.get_nowait().rstrip()
                recent_lines.append(ln)
                print(f"[OpenClaw] {ln}", flush=True)
            tail = "\n".join(list(recent_lines)[-18:]) or "(no output)"
            err_plain = f"OpenClaw Gateway stopped unexpectedly (exit code {rc}):\n{tail[-2500:]}"
            log(err_plain)
            notify_user(
                f"❌ <b>OpenClaw Gateway stopped (exit {esc(rc)})</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"<pre>{esc(tail[-2500:])}</pre>",
                use_openclaw=False,
            )
            return rc if rc != 0 else 1

        time.sleep(0.5)


if __name__ == "__main__":
    sys.exit(run_openclaw_gateway_loop())
