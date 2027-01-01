"""ClawReel — 100% Telegram-Controlled GitHub Actions Bot (Pure Python).

Features:
- Friendly Amharic greeting on startup and /start
- Clear error reporting in BOTH Telegram and GitHub Actions logs (never silent!)
- Live diagnostics via /diag and startup secret/token verification
- Multi-model fallback queue supplied at launch or updated via /set_models
- Google Colab Playwright cookie bridge (+ Drive Queue backup)
- Live zero-downtime hot self-update when new file changes are pushed to GitHub
  (preserves models, pending job, and active state; never drops cookies.json)
- Runs continuously until the authorized user sends /stop in Telegram
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

from telegram import BotCommand, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, Conflict, Forbidden, InvalidToken, TelegramError
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from clawreel.aistudio_cookie_bridge import open_aistudio_with_cookies
from clawreel.colab_cookie_bridge import open_colab_with_cookies
from clawreel.director import QUALITY_PRESETS, generate_package, list_live_api_models
from clawreel.drive_queue import DriveQueue
from clawreel.model_router import VALID_AI_MODES, ModelRouter

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stdout,
    force=True,
)
# Reduce noisy HTTP polling logs while keeping warnings/errors visible
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
log = logging.getLogger("clawreel.bot")

STOP_FLAG = Path(".clawreel_stop")
STATE_FILE = Path("clawreel_state.json")

AUTHORIZED_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
BRIDGE_MODE = os.environ.get("CLAWREEL_BRIDGE_MODE", "hybrid")
MAX_RUNTIME_SEC = int(os.environ.get("CLAWREEL_MAX_RUNTIME_MIN", "340")) * 60
UPDATE_CHECK_SEC = max(15, int(os.environ.get("CLAWREEL_UPDATE_CHECK_SEC", "30")))
AUTO_UPDATE_ENABLED = os.environ.get("CLAWREEL_AUTO_UPDATE", "true").lower() == "true"
GIT_BRANCH = os.environ.get("CLAWREEL_GIT_BRANCH", "").strip()

# Preserve total GitHub Action start time across in-place hot reloads
_env_start = os.environ.get("CLAWREEL_ACTION_START_EPOCH", "").strip()
ACTION_START_EPOCH = float(_env_start) if _env_start.isdigit() else time.time()

RELOAD_EXIT_CODE = 75
HANDOFF_EXIT_CODE = 42
FATAL_CONFIG_EXIT_CODE = 78

router = ModelRouter()
pending_package: dict | None = None
last_job_id: str | None = None
reloaded_info: dict | None = None
last_bad_sha: str | None = None
last_error: str = ""
bot_username: str = ""
quality_preset: str = os.environ.get("CLAWREEL_QUALITY_PRESET", "fast-real").strip().lower()
if quality_preset not in QUALITY_PRESETS:
    quality_preset = "fast-real"
ai_mode: str = os.environ.get("CLAWREEL_AI_MODE", "").strip().lower()
if ai_mode not in VALID_AI_MODES:
    ai_mode = (
        "cookie-first"
        if os.environ.get("CLAWREEL_AISTUDIO_COOKIE_MODE", "false").lower() == "true"
        else "api-first"
    )
stop_event = asyncio.Event()
exit_code = 0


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


def format_error(exc: BaseException, context: str = "") -> str:
    global last_error
    detail = f"{type(exc).__name__}: {exc}".strip()
    prefix = f"[{context}] " if context else ""
    msg = f"{prefix}{detail}"
    last_error = msg[:500]
    log.error("ERROR %s\n%s", msg, traceback.format_exc())
    return msg[:1800]


def run_cmd(args: list[str], timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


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
    try:
        res = run_cmd(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], timeout=10)
        ref = res.stdout.strip()
        if "/" in ref:
            return ref.split("/", 1)[1]
    except Exception:
        pass
    return "main"


def env_checklist_lines() -> list[str]:
    def flag(name: str) -> str:
        return "SET" if os.environ.get(name, "").strip() else "MISSING"

    chat_state = "MISSING"
    if AUTHORIZED_CHAT_ID:
        cleaned = AUTHORIZED_CHAT_ID.lstrip("-")
        chat_state = "SET (numeric)" if cleaned.isdigit() else "INVALID (ቁጥር ብቻ መሆን አለበት)"

    cookies_file = "EXISTS" if Path("cookies.json").exists() else "MISSING"
    return [
        f"TELEGRAM_BOT_TOKEN: {flag('TELEGRAM_BOT_TOKEN')}",
        f"TELEGRAM_CHAT_ID: {chat_state}",
        f"GEMINI_API_KEY: {flag('GEMINI_API_KEY')}",
        f"COLAB_NOTEBOOK_URL: {flag('COLAB_NOTEBOOK_URL')}",
        f"COLAB_COOKIES_B64: {flag('COLAB_COOKIES_B64')} (cookies.json: {cookies_file})",
        f"GOOGLE_DRIVE_FOLDER_ID: {flag('GOOGLE_DRIVE_FOLDER_ID')}",
        f"GOOGLE_SERVICE_ACCOUNT_JSON: {flag('GOOGLE_SERVICE_ACCOUNT_JSON')}",
        f"Bridge Mode: {BRIDGE_MODE}",
        f"Models ({len(router.models)}): {', '.join(router.models) or 'EMPTY'}",
    ]


def log_startup_diagnostics() -> None:
    log.info("=== ClawReel Startup Diagnostics ===")
    log.info("Commit: %s | Branch: %s | Auto-Update: %s (%ss)", current_commit_short(), detect_git_branch(), AUTO_UPDATE_ENABLED, UPDATE_CHECK_SEC)
    for line in env_checklist_lines():
        log.info("  %s", line)
    log.info("====================================")


def uptime_text() -> str:
    elapsed = max(0, int(time.time() - ACTION_START_EPOCH))
    mins, secs = divmod(elapsed, 60)
    hrs, mins = divmod(mins, 60)
    return f"{hrs}h {mins}m {secs}s"


async def safe_reply(update: Update | None, text: str, html_mode: bool = True) -> None:
    if not update or not update.effective_message:
        log.warning("safe_reply called without effective_message; text=%s", text[:200])
        return
    chunks = [text[i : i + 3900] for i in range(0, max(1, len(text)), 3900)]
    for chunk in chunks:
        try:
            await update.effective_message.reply_text(
                chunk,
                parse_mode=ParseMode.HTML if html_mode else None,
                disable_web_page_preview=True,
            )
        except BadRequest as exc:
            if html_mode:
                log.warning("HTML reply rejected (%s) — retrying as plain text.", exc)
                try:
                    await update.effective_message.reply_text(
                        chunk,
                        disable_web_page_preview=True,
                    )
                except TelegramError as exc2:
                    log.error("Plain reply also failed: %s: %s", type(exc2).__name__, exc2)
            else:
                log.error("Failed to send Telegram reply: %s: %s", type(exc).__name__, exc)
        except TelegramError as exc:
            log.error("Failed to send Telegram reply: %s: %s", type(exc).__name__, exc)


async def send_admin_message(app: Application, text: str, html_mode: bool = True) -> bool:
    if not AUTHORIZED_CHAT_ID:
        log.warning("TELEGRAM_CHAT_ID is empty — skipping proactive startup message.")
        return False
    chunks = [text[i : i + 3900] for i in range(0, max(1, len(text)), 3900)]
    ok = True
    for chunk in chunks:
        try:
            await app.bot.send_message(
                chat_id=AUTHORIZED_CHAT_ID,
                text=chunk,
                parse_mode=ParseMode.HTML if html_mode else None,
                disable_web_page_preview=True,
            )
        except Forbidden as exc:
            ok = False
            log.error(
                "STARTUP MESSAGE BLOCKED (%s). Fix: Telegram ላይ @%s ን ከፍተህ START ተጫን! Detail: %s",
                type(exc).__name__,
                bot_username or "your_bot",
                exc,
            )
        except BadRequest as exc:
            if html_mode:
                try:
                    await app.bot.send_message(
                        chat_id=AUTHORIZED_CHAT_ID,
                        text=chunk,
                        disable_web_page_preview=True,
                    )
                    continue
                except TelegramError:
                    pass
            ok = False
            log.error(
                "STARTUP MESSAGE FAILED (%s). Fix: TELEGRAM_CHAT_ID secret ትክክለኛ ቁጥር መሆኑን አረጋግጥ (እና bot-ኡን START በለው)! Detail: %s",
                type(exc).__name__,
                exc,
            )
        except TelegramError as exc:
            ok = False
            log.error("STARTUP MESSAGE ERROR (%s): %s", type(exc).__name__, exc)
    return ok


async def check_auth(update: Update) -> bool:
    chat = update.effective_chat
    chat_id = str(chat.id) if chat else "unknown"
    text = (update.effective_message.text or "") if update.effective_message else ""
    log.info("Incoming update from chat_id=%s text=%r", chat_id, text[:80])

    if not AUTHORIZED_CHAT_ID:
        return True
    if chat and chat_id == AUTHORIZED_CHAT_ID:
        return True

    log.warning(
        "UNAUTHORIZED chat_id=%s (does not match TELEGRAM_CHAT_ID secret). Replying with sender's own chat_id for easy setup.",
        chat_id,
    )
    await safe_reply(
        update,
        "⚠️ <b>ያልተመዘገበ Chat ID</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 የአንተ ID: <code>{esc(chat_id)}</code>\n\n"
        "GitHub → <b>Settings → Secrets → Actions → TELEGRAM_CHAT_ID</b> ላይ "
        "ይህን ቁጥር አስገብተህ Action-ኡን እንደገና ጀምር።",
    )
    return False


def save_state(reloaded_from: str = "", changed_files: list[str] | None = None) -> None:
    payload: dict = {
        "models": router.models,
        "active_index": router.active_index,
        "last_job_id": last_job_id,
        "pending_package": pending_package,
        "quality_preset": quality_preset,
        "ai_mode": ai_mode,
    }
    if reloaded_from:
        payload["reloaded_from"] = reloaded_from
        payload["changed_files"] = changed_files or []
    STATE_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def restore_state() -> None:
    global last_job_id, pending_package, reloaded_info, quality_preset, ai_mode
    if not STATE_FILE.exists():
        return
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        saved_models = data.get("models")
        if isinstance(saved_models, list) and saved_models:
            router.models = [str(m) for m in saved_models if m]
            router.active_index = int(data.get("active_index", 0)) % len(router.models)
            router.stats = {
                m: router.stats.get(m, {"ok": 0, "fail": 0, "last_error": ""})
                for m in router.models
            }
        last_job_id = data.get("last_job_id")
        pending_package = data.get("pending_package")
        saved_q = str(data.get("quality_preset", "")).strip().lower()
        if saved_q in QUALITY_PRESETS:
            quality_preset = saved_q
        saved_ai = str(data.get("ai_mode", "")).strip().lower()
        if saved_ai in VALID_AI_MODES:
            ai_mode = saved_ai
        if data.get("reloaded_from"):
            reloaded_info = {
                "from": data["reloaded_from"],
                "files": data.get("changed_files", []),
            }
            save_state()
    except Exception as exc:
        log.warning("Warning restoring state: %s", exc)


def check_and_apply_git_update(force: bool = False) -> dict:
    """Fetches GitHub origin and safely pulls new commits without killing cookies.json."""
    global last_bad_sha
    if not Path(".git").exists():
        return {"updated": False, "reason": "Not a git repository."}

    branch = detect_git_branch()
    old_sha = current_commit_short()

    fetch = run_cmd(["git", "fetch", "origin", branch, "--quiet"], timeout=30)
    if fetch.returncode != 0:
        return {"updated": False, "reason": f"git fetch failed: {fetch.stderr.strip()[:160]}"}

    remote_res = run_cmd(["git", "rev-parse", "--short", f"origin/{branch}"], timeout=10)
    if remote_res.returncode != 0:
        return {"updated": False, "reason": "Could not resolve remote HEAD."}

    new_sha = remote_res.stdout.strip()
    if not new_sha or new_sha == old_sha:
        last_bad_sha = None
        return {"updated": False, "sha": old_sha, "branch": branch}

    if not force and last_bad_sha == new_sha:
        return {"updated": False, "sha": old_sha, "branch": branch}

    diff_res = run_cmd(
        ["git", "diff", "--name-only", "HEAD", f"origin/{branch}"],
        timeout=15,
    )
    changed_files = [line.strip() for line in diff_res.stdout.splitlines() if line.strip()]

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
                "error": f"Syntax error in new commit ({new_sha}) — rolled back to {old_sha}:\n{chk.stderr.strip()[:350]}",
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


async def send_screenshot(update: Update, path: str, caption: str) -> None:
    if path and Path(path).exists() and update.effective_message:
        try:
            with open(path, "rb") as img:
                await update.effective_message.reply_photo(photo=img, caption=caption[:1000])
            return
        except TelegramError as exc:
            log.error("Failed to send screenshot: %s", exc)
    await safe_reply(update, caption)


def build_greeting_text(compact: bool = False) -> str:
    sha = current_commit_short()
    auto_badge = f"ON ({UPDATE_CHECK_SEC}s)" if AUTO_UPDATE_ENABLED else "OFF"
    models_text = ", ".join(router.models) if router.models else "Empty"
    header = (
        "🎬 <b>ClawReel ዝግጁ ነው!</b>\n"
        "<i>ሰላም! እንኳን በደህና መጣህ 👋</i>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 <b>Bot</b> · <code>@{esc(bot_username or 'clawreel')}</code>\n"
        f"🏷 <b>Version</b> · <code>{esc(sha)}</code>\n"
        f"🧠 <b>Model</b> · <code>{esc(router.current_model or 'None')}</code>\n"
        f"🔀 <b>Queue</b> · <code>{esc(models_text)}</code>\n"
        f"🎞 <b>Quality</b> · <code>{esc(quality_preset)}</code>\n"
        f"🍪 <b>AI Mode</b> · <code>{esc(ai_mode)}</code>\n"
        f"🌉 <b>Bridge</b> · <code>{esc(BRIDGE_MODE)}</code>\n"
        f"🔄 <b>Auto-Update</b> · <code>{esc(auto_badge)}</code>\n"
        f"⏱ <b>Uptime</b> · <code>{esc(uptime_text())}</code>"
    )
    if compact:
        return header + "\n━━━━━━━━━━━━━━━━━━━━\n💡 ትእዛዞችን ለማየት /start ን ተጫን ወይም ርዕስ ላክ!"
    return (
        header
        + "\n\n📋 <b>ትእዛዞች</b>\n"
        "  ├ /start — ሰላምታና መመሪያ\n"
        "  ├ /quality — ፍጥነት እና ጥራት ቀይር\n"
        "  ├ /ai_mode — AI cookie / API ምረጥ\n"
        "  ├ /aistudio_shot — AI Studio cookie ፈትሽ\n"
        "  ├ /diag — Secrets & ስህተት ፍተሻ\n"
        "  ├ /models — የ fallback ሞዴሎች\n"
        "  ├ /api_models — ቀጥታ API ሞዴሎች\n"
        "  ├ /set_models — ሞዴሎችን ቀይር\n"
        "  ├ /run — Colab ሥራ ጀምር\n"
        "  ├ /shot — የ Colab screenshot\n"
        "  ├ /update — GitHub ለውጥ አዘምን\n"
        "  ├ /status — የ Job ሁኔታ\n"
        "  └ /stop — Action-ኡን አቁም\n\n"
        "✨ <i>ወይም የምትፈልገውን የ YouTube ርዕስ በቀጥታ ላክልኝ!</i>"
    )


async def cmd_start(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    await safe_reply(update, build_greeting_text(compact=False))


async def cmd_ai_mode(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global ai_mode
    if not await check_auth(update):
        return
    arg = " ".join(ctx.args).strip().lower()
    if arg in VALID_AI_MODES:
        ai_mode = arg
        save_state()
        await safe_reply(
            update,
            f"✅ <b>AI Generation Mode ተቀይሯል</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🍪 <b>Mode</b> · <code>{esc(ai_mode)}</code>",
        )
        return
    lines = "\n".join(
        f"  • <code>{esc(m)}</code>{' ✅' if m == ai_mode else ''}" for m in VALID_AI_MODES
    )
    await safe_reply(
        update,
        "🍪 <b>AI Source Mode (Dev Cookie vs Prod API)</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"{lines}\n\n"
        "💡 ለመቀየር:\n<code>/ai_mode cookie-first</code> ወይም <code>/ai_mode api-only</code>",
    )


async def cmd_aistudio_shot(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    await safe_reply(update, "📸 <i>Google AI Studio-ን በ cookies.json እየከፈትኩ ነው...</i>")
    try:
        res = await asyncio.to_thread(open_aistudio_with_cookies, None, "cookies.json")
        await send_screenshot(update, res.get("screenshot", ""), res.get("reason", "AI Studio check"))
    except Exception as exc:
        await safe_reply(update, f"❌ <b>AI Studio shot error</b>\n<pre>{esc(format_error(exc, 'aistudio_shot'))}</pre>")


async def cmd_quality(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global quality_preset
    if not await check_auth(update):
        return
    arg = " ".join(ctx.args).strip().lower()
    if arg in QUALITY_PRESETS:
        quality_preset = arg
        save_state()
        await safe_reply(
            update,
            f"✅ <b>Quality Preset ተቀይሯል</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🎞 <b>Selected</b> · <code>{esc(quality_preset)}</code>\n"
            f"ℹ️ <code>{esc(QUALITY_PRESETS[quality_preset]['desc'])}</code>",
        )
        return

    lines = "\n".join(
        f"  • <code>{esc(k)}</code>{' ✅' if k == quality_preset else ''} — {esc(v['desc'])}"
        for k, v in QUALITY_PRESETS.items()
    )
    await safe_reply(
        update,
        "🎞 <b>Render Quality & Speed</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"{lines}\n\n"
        "💡 ለመቀየር:\n<code>/quality fast-real</code> ወይም <code>/quality ultra-real</code> ወይም <code>/quality turbo</code>",
    )


async def cmd_diag(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    chat_id = update.effective_chat.id if update.effective_chat else "unknown"
    checklist = "\n".join(f"  • <code>{esc(line)}</code>" for line in env_checklist_lines())
    report = (
        "🩺 <b>ClawReel Diagnostics</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 <b>Bot</b> · <code>@{esc(bot_username or 'unknown')}</code>\n"
        f"👤 <b>Chat ID</b> · <code>{esc(chat_id)}</code>\n"
        f"🏷 <b>Version</b> · <code>{esc(current_commit_short())}</code> (<code>{esc(detect_git_branch())}</code>)\n"
        f"⏱ <b>Uptime</b> · <code>{esc(uptime_text())}</code>\n\n"
        f"🔐 <b>Config Checklist</b>\n{checklist}\n\n"
        f"🚨 <b>Last Error</b>\n<code>{esc(last_error or 'None ✅')}</code>"
    )
    await safe_reply(update, report)


async def cmd_models(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    await safe_reply(
        update,
        "🧠 <b>Model Fallback Queue</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"<pre>{esc(router.status_report())}</pre>",
    )


async def cmd_api_models(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    try:
        models = list_live_api_models()
        lines = "\n".join(f"  • <code>{esc(m)}</code>" for m in models[:45])
        await safe_reply(
            update,
            "🌐 <b>Live Gemini API Models</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"{lines}\n\n"
            "💡 ለመቀየር:\n<code>/set_models m1, m2, m3</code>",
        )
    except Exception as exc:
        await safe_reply(update, f"❌ <b>Failed to list models</b>\n<pre>{esc(format_error(exc, 'api_models'))}</pre>")


async def cmd_set_models(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    raw = " ".join(ctx.args)
    try:
        updated = router.set_models(raw)
        save_state()
        await safe_reply(
            update,
            f"✅ <b>Fallback Queue ተዘምኗል ({len(updated)} models)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"<pre>{esc(router.status_report())}</pre>",
        )
    except Exception as exc:
        await safe_reply(update, f"❌ <b>Model update error</b>\n<pre>{esc(format_error(exc, 'set_models'))}</pre>")


async def cmd_shot(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    if BRIDGE_MODE == "drive-queue":
        await safe_reply(
            update,
            "⚠️ <b>Screenshot በዚህ mode አይሰራም</b>\n"
            "አሁን <code>drive-queue</code> mode ላይ ነህ (Chromium አልተጫነም)።\n"
            "በ <code>hybrid</code> ወይም <code>playwright</code> አስጀምረው።",
        )
        return
    await safe_reply(update, "📸 <i>Google Colab-ን በ cookie ከፍቼ screenshot በማምጣት ላይ ነኝ...</i>")
    try:
        res = await asyncio.to_thread(open_colab_with_cookies, None, "cookies.json", False, "")
        await send_screenshot(update, res.get("screenshot", ""), res.get("reason", "Screenshot finished"))
    except Exception as exc:
        await safe_reply(update, f"❌ <b>Screenshot error</b>\n<pre>{esc(format_error(exc, 'shot'))}</pre>")


async def cmd_update(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global exit_code
    if not await check_auth(update):
        return
    await safe_reply(update, "🔄 <i>GitHub ላይ አዲስ ለውጥ በመፈተሽ ላይ ነኝ...</i>")
    try:
        res = await asyncio.to_thread(check_and_apply_git_update, True)
    except Exception as exc:
        await safe_reply(update, f"❌ <b>Update error</b>\n<pre>{esc(format_error(exc, 'update'))}</pre>")
        return

    if res.get("error"):
        await safe_reply(update, f"⚠️ <b>Update Rollback</b>\n<pre>{esc(res['error'])}</pre>")
        return
    if not res.get("updated"):
        reason = f"\n<i>{esc(res['reason'])}</i>" if res.get("reason") else ""
        await safe_reply(
            update,
            f"✅ ቀድሞውኑ በአዲሱ version (<code>{esc(current_commit_short())}</code>) ላይ ነህ!{reason}",
        )
        return

    changed = res.get("changed_files", [])
    save_state(reloaded_from=res["old_sha"], changed_files=changed)
    exit_code = RELOAD_EXIT_CODE
    await safe_reply(
        update,
        "🔄 <b>አዲስ ለውጥ ተገኘ!</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🏷 <code>{esc(res['old_sha'])}</code> → <code>{esc(res['new_sha'])}</code>\n"
        f"📁 <b>ፋይሎች</b>\n{format_files_html(changed)}\n\n"
        "⏳ <i>ሳይቋረጥ እራሴን በ 1 ሰከንድ እያዘመንኩ ነው...</i>",
    )
    stop_event.set()


async def cmd_status(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    job_info = "No job dispatched yet."
    if last_job_id:
        try:
            q = DriveQueue()
            job_info = json.dumps(q.get_status(last_job_id), indent=2)
        except Exception as exc:
            job_info = f"Job {last_job_id} — Drive error: {format_error(exc, 'status')}"
    await safe_reply(
        update,
        "📊 <b>ClawReel Status</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🏷 <b>Version</b> · <code>{esc(current_commit_short())}</code> (<code>{esc(detect_git_branch())}</code>)\n"
        f"⏱ <b>Uptime</b> · <code>{esc(uptime_text())}</code>\n"
        f"🌉 <b>Bridge</b> · <code>{esc(BRIDGE_MODE)}</code>\n"
        f"🔄 <b>Auto-Update</b> · <code>{'ON' if AUTO_UPDATE_ENABLED else 'OFF'} ({UPDATE_CHECK_SEC}s)</code>\n"
        f"🚨 <b>Last Error</b> · <code>{esc(last_error or 'None')}</code>\n\n"
        f"🧠 <b>Models</b>\n<pre>{esc(router.status_report())}</pre>\n\n"
        f"🎞 <b>Last Job</b>\n<pre>{esc(job_info)}</pre>",
    )


async def cmd_run(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global last_job_id
    if not await check_auth(update):
        return
    if not pending_package:
        await safe_reply(update, "ℹ️ ዝግጁ ርዕስ የለም — መጀመሪያ የ YouTube ርዕስ ላክልኝ።")
        return

    try:
        q = DriveQueue()
        last_job_id = q.enqueue(pending_package)
        save_state()
        await safe_reply(
            update,
            f"✅ <b>Job ወደ Google Drive ተልኳል</b>\n"
            f"🆔 <code>{esc(last_job_id)}</code> → <code>clawreel_jobs/</code>",
        )
    except Exception as exc:
        await safe_reply(update, f"⚠️ <b>Drive enqueue error</b>\n<pre>{esc(format_error(exc, 'drive_enqueue'))}</pre>")

    if BRIDGE_MODE in ("hybrid", "playwright"):
        await safe_reply(update, "🚀 <i>Google Colab-ን በ Playwright + cookie እየከፈትኩ ነው...</i>")
        try:
            res = await asyncio.to_thread(
                open_colab_with_cookies, None, "cookies.json", True, last_job_id or ""
            )
            await send_screenshot(update, res.get("screenshot", ""), res.get("reason", ""))
            if not res.get("ok"):
                await safe_reply(
                    update,
                    "💡 <b>Drive Queue Backup ዝግጁ ነው</b>\n"
                    "ስልክህ Chrome ላይ <code>clawreel_master_render.ipynb</code> ን 1 ጊዜ <b>Run all</b> ተጫን።",
                )
        except Exception as exc:
            await safe_reply(update, f"❌ <b>Playwright error</b>\n<pre>{esc(format_error(exc, 'playwright'))}</pre>")
    else:
        await safe_reply(
            update,
            "💡 <b>Drive Queue ዝግጁ ነው</b>\n"
            "<code>clawreel_master_render.ipynb</code> ን 1 ጊዜ <b>Run all</b> ተጫን።",
        )


async def cmd_stop(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global exit_code
    if not await check_auth(update):
        return
    STOP_FLAG.write_text("stopped_by_user", encoding="utf-8")
    exit_code = 0
    await safe_reply(
        update,
        "👋 <b>ደህና ሁን!</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "ClawReel GitHub Action በንጽሕና ቆሟል።\n"
        f"⏱ <b>Total Uptime</b> · <code>{esc(uptime_text())}</code>\n"
        "🔒 Auto-restart ተዘግቷል።",
    )
    stop_event.set()


async def handle_topic(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global pending_package
    if not await check_auth(update):
        return
    if not update.effective_message or not update.effective_message.text:
        return
    topic = update.effective_message.text.strip()
    if not topic:
        return

    await safe_reply(
        update,
        "⚙️ <b>Production Package በማዘጋጀት ላይ ነኝ...</b>\n"
        f"🧠 Model · <code>{esc(router.current_model or 'none')}</code>\n"
        "<i>Script + Blender bpy + Edit Plan</i>",
    )
    fallback_notes: list[str] = []

    def on_fallback(failed: str, nxt: str, err: str) -> None:
        fallback_notes.append(f"Rotated: {failed} → {nxt} ({err[:80]})")

    try:
        pkg = await asyncio.to_thread(
            generate_package, topic, router, on_fallback, quality_preset, ai_mode
        )
        if router.last_aistudio_screenshot:
            await send_screenshot(
                update,
                router.last_aistudio_screenshot,
                f"AI Studio ({pkg.get('modelUsed', 'cookie')})",
            )
        pending_package = pkg
        save_state()
        note_block = (
            "🔀 <b>Model Fallback</b>\n"
            + "\n".join(f"  • <code>{esc(n)}</code>" for n in fallback_notes)
            + "\n\n"
            if fallback_notes
            else ""
        )
        ep = pkg.get("editPlan", {})
        await safe_reply(
            update,
            note_block
            + "✅ <b>Video Package ዝግጁ ነው!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🎬 <b>{esc(pkg.get('title', topic))}</b>\n"
            f"🧠 <b>Model</b> · <code>{esc(pkg.get('modelUsed', 'unknown'))}</code>\n"
            f"🎞 <b>Scenes</b> · <code>{len(pkg.get('scenes', []))}</code>\n"
            f"⏳ <b>Est. Render</b> · <code>{esc(pkg.get('estimatedRenderMinutes', '?'))} min</code>\n"
            f"📐 <b>Output</b> · <code>{esc(ep.get('resolution', '1080x1920'))} @ {esc(ep.get('fps', 30))}fps ({esc(ep.get('aspectRatio', '9:16'))})</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🚀 <b>ለመጀመር</b> /run <b>ብለህ ላክ!</b>",
        )
    except Exception as exc:
        await safe_reply(
            update,
            "❌ <b>Generation failed across all models</b>\n"
            f"<pre>{esc(format_error(exc, 'generate_package'))}</pre>",
        )


async def on_telegram_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    err = context.error
    if err is None:
        return
    if isinstance(err, Conflict):
        msg = (
            "Conflict: ሌላ ClawReel bot instance በተመሳሳይ TELEGRAM_BOT_TOKEN እየሰራ ነው! "
            "GitHub Actions → ሌሎች የሚሮጡ workflows ካሉ አቁማቸው።"
        )
        log.error(msg)
        return
    detail = format_error(err, "telegram_error")
    if isinstance(update, Update) and update.effective_message:
        await safe_reply(update, f"❌ <b>Bot error</b>\n<pre>{esc(detail)}</pre>")


async def git_auto_updater(app: Application) -> None:
    """Checks GitHub continuously and hot-reloads new code without stopping the Action."""
    global exit_code
    if not AUTO_UPDATE_ENABLED:
        return
    while not stop_event.is_set():
        await asyncio.sleep(UPDATE_CHECK_SEC)
        if stop_event.is_set():
            break
        try:
            res = await asyncio.to_thread(check_and_apply_git_update, False)
        except Exception as exc:
            log.warning("[Auto-Update] Check error: %s", exc)
            continue

        if res.get("error"):
            await send_admin_message(
                app,
                f"⚠️ <b>Auto-Update Rollback</b>\n<pre>{esc(res['error'])}</pre>",
            )
            continue

        if res.get("updated"):
            changed = res.get("changed_files", [])
            save_state(reloaded_from=res["old_sha"], changed_files=changed)
            exit_code = RELOAD_EXIT_CODE
            await send_admin_message(
                app,
                "🔄 <b>አዲስ ለውጥ GitHub ላይ ተገኝቷል</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"🏷 <code>{esc(res['old_sha'])}</code> → <code>{esc(res['new_sha'])}</code>\n"
                f"📁 <b>ፋይሎች</b>\n{format_files_html(changed)}\n\n"
                "⏳ <i>ሳይቋረጥ እራሴን በማዘመን ላይ ነኝ...</i>",
            )
            stop_event.set()
            return


async def runtime_watchdog(app: Application) -> None:
    global exit_code
    while not stop_event.is_set():
        await asyncio.sleep(20)
        if time.time() - ACTION_START_EPOCH >= MAX_RUNTIME_SEC:
            save_state()
            exit_code = HANDOFF_EXIT_CODE
            await send_admin_message(
                app,
                "⏳ <b>የ 6 ሰዓት GitHub ገደብ ደርሷል</b>\n"
                "<i>ሳይቋረጥ ወደ አዲስ run እያስተላለፍኩ ነው...</i>",
            )
            stop_event.set()


async def main() -> None:
    global bot_username
    log_startup_diagnostics()

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        log.critical("FATAL: TELEGRAM_BOT_TOKEN is missing from GitHub Actions Secrets!")
        sys.exit(FATAL_CONFIG_EXIT_CODE)

    restore_state()

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_start))
    app.add_handler(CommandHandler("quality", cmd_quality))
    app.add_handler(CommandHandler("ai_mode", cmd_ai_mode))
    app.add_handler(CommandHandler("aistudio_shot", cmd_aistudio_shot))
    app.add_handler(CommandHandler("diag", cmd_diag))
    app.add_handler(CommandHandler("models", cmd_models))
    app.add_handler(CommandHandler("api_models", cmd_api_models))
    app.add_handler(CommandHandler("set_models", cmd_set_models))
    app.add_handler(CommandHandler("run", cmd_run))
    app.add_handler(CommandHandler("shot", cmd_shot))
    app.add_handler(CommandHandler("update", cmd_update))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("stop", cmd_stop))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_topic))
    app.add_error_handler(on_telegram_error)

    try:
        await app.initialize()
        me = await app.bot.get_me()
        bot_username = me.username or ""
        log.info("Telegram token VERIFIED! Connected as @%s (id=%s)", bot_username, me.id)
    except InvalidToken as exc:
        log.critical(
            "FATAL: TELEGRAM_BOT_TOKEN is INVALID! Copy a fresh token from @BotFather into GitHub Secrets. Detail: %s",
            exc,
        )
        sys.exit(FATAL_CONFIG_EXIT_CODE)
    except Exception as exc:
        log.critical("FATAL: Could not connect to Telegram API: %s: %s", type(exc).__name__, exc)
        sys.exit(1)

    try:
        await app.bot.set_my_commands(
            [
                BotCommand("start", "ሰላምታና መመሪያ"),
                BotCommand("quality", "ፍጥነት እና ጥራት (turbo/fast-real/ultra-real)"),
                BotCommand("ai_mode", "AI Source (cookie-first / api-first / api-only)"),
                BotCommand("aistudio_shot", "AI Studio cookie screenshot"),
                BotCommand("diag", "Secrets & ስህተት ፍተሻ"),
                BotCommand("models", "የ fallback ሞዴሎች"),
                BotCommand("api_models", "ቀጥታ API ሞዴሎች"),
                BotCommand("set_models", "ሞዴሎችን ቀይር"),
                BotCommand("run", "Colab ሥራ ጀምር"),
                BotCommand("shot", "የ Colab screenshot"),
                BotCommand("update", "GitHub ለውጥ አዘምን"),
                BotCommand("status", "የ Job ሁኔታ"),
                BotCommand("stop", "Action-ኡን አቁም"),
            ]
        )
    except Exception as exc:
        log.warning("Could not register Telegram Menu commands: %s", exc)

    await app.start()
    # Keep pending updates so /start sent while GitHub Actions was booting is NOT dropped
    await app.updater.start_polling(drop_pending_updates=False)
    log.info("Telegram polling STARTED and listening for messages...")

    if reloaded_info:
        await send_admin_message(
            app,
            "✅ <b>ሳይቋረጥ ተዘምኜ ተመልሻለሁ!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🏷 <code>{esc(reloaded_info['from'])}</code> → <code>{esc(current_commit_short())}</code>\n"
            f"📁 <b>የተቀየሩ ፋይሎች</b>\n{format_files_html(reloaded_info.get('files', []))}\n\n"
            f"🧠 <b>Model</b> · <code>{esc(router.current_model or 'None')}</code>\n"
            f"⏱ <b>Uptime</b> · <code>{esc(uptime_text())}</code>",
        )
    else:
        sent = await send_admin_message(app, build_greeting_text(compact=True))
        if not sent:
            log.warning(
                "Startup greeting could not be delivered proactively. "
                "Open @%s in Telegram and press START (or send /diag).",
                bot_username or "your_bot",
            )

    watchdog = asyncio.create_task(runtime_watchdog(app))
    updater = asyncio.create_task(git_auto_updater(app))
    await stop_event.wait()
    watchdog.cancel()
    updater.cancel()

    await app.updater.stop()
    await app.stop()
    await app.shutdown()
    sys.exit(exit_code)


if __name__ == "__main__":
    asyncio.run(main())
