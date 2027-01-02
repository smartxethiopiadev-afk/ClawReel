"""ClawReel — Zero-Drive Standalone Telegram Bot (No OpenClaw · AI Studio Cookies as Brain).

Features:
- Fast startup (zero Node.js / OpenClaw overhead)
- ZERO Google Drive required: uses GitHub branch `clawreel-queue` via built-in `GITHUB_TOKEN`
- AI Studio Cookies (`AISTUDIO_COOKIES_JSON` / `COLAB_COOKIES_JSON`) act as the
  primary Brain for Chat, 3D Video scripts, YouTube analysis, and Voice Gen
  (API keys are optional backup only when cookies fail or expire)
- Zero-API smart routing: 12 persistent mobile buttons + commands + Amharic/English
  keyword rules + automatic YouTube link detection
- Google Colab auto-open via Playwright + clickable `🚀 Open Colab Notebook` inline button
- Live zero-downtime hot self-update from GitHub until /stop
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, Conflict, Forbidden, InvalidToken, TelegramError
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from clawreel.aistudio_bridge import run_aistudio_action
from clawreel.colab_cookie_bridge import open_colab_with_cookies, resolve_colab_notebook_url
from clawreel.director import (
    QUALITY_PRESETS,
    generate_package,
    generate_package_via_aistudio,
    list_live_api_models,
)
from clawreel.drive_queue import DriveQueue
from clawreel.github_queue import GitHubQueue, is_github_queue_configured
from clawreel.model_router import ModelRouter, get_gemini_api_keys
from clawreel.telegram_ui import BOT_MENU_COMMANDS, MAIN_KEYBOARD
from clawreel.thumbnail_gen import generate_thumbnail
from clawreel.youtube_clipper import analyze_youtube_podcast

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stdout,
    force=True,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
log = logging.getLogger("clawreel.bot")

STOP_FLAG = Path(".clawreel_stop")
STATE_FILE = Path("clawreel_state.json")

AUTHORIZED_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
BRIDGE_MODE = os.environ.get("CLAWREEL_BRIDGE_MODE", "hybrid")
QUEUE_MODE = os.environ.get("CLAWREEL_QUEUE_MODE", "github").strip().lower()
MAX_RUNTIME_SEC = int(os.environ.get("CLAWREEL_MAX_RUNTIME_MIN", "340")) * 60
UPDATE_CHECK_SEC = max(15, int(os.environ.get("CLAWREEL_UPDATE_CHECK_SEC", "30")))
AUTO_UPDATE_ENABLED = os.environ.get("CLAWREEL_AUTO_UPDATE", "true").lower() == "true"
GIT_BRANCH = os.environ.get("CLAWREEL_GIT_BRANCH", "").strip()

_env_start = os.environ.get("CLAWREEL_ACTION_START_EPOCH", "").strip()
ACTION_START_EPOCH = float(_env_start) if _env_start.isdigit() else time.time()

RELOAD_EXIT_CODE = 75
HANDOFF_EXIT_CODE = 42
FATAL_CONFIG_EXIT_CODE = 78

YOUTUBE_URL_RE = re.compile(r"https?://(?:www\.|m\.)?(?:youtube\.com/\S+|youtu\.be/\S+)", re.IGNORECASE)

router = ModelRouter()
pending_package: dict | None = None
last_job_id: str | None = None
last_aistudio_url: str = ""
pending_action: str = ""
reloaded_info: dict | None = None
last_bad_sha: str | None = None
last_error: str = ""
bot_username: str = ""
quality_preset: str = os.environ.get("CLAWREEL_QUALITY_PRESET", "fast-real").strip().lower()
if quality_preset not in QUALITY_PRESETS:
    quality_preset = "fast-real"
stop_event = asyncio.Event()
exit_code = 0


def _get_queue():
    if QUEUE_MODE == "drive":
        return DriveQueue(), "Google Drive"
    if is_github_queue_configured():
        return GitHubQueue(), "GitHub Zero-Drive (clawreel-queue)"
    return DriveQueue(), "Google Drive"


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
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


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


def has_cookie_creds() -> bool:
    return bool(
        Path("cookies.json").exists()
        or os.environ.get("AISTUDIO_COOKIES_JSON", "").strip()
        or os.environ.get("COLAB_COOKIES_JSON", "").strip()
    )


def env_checklist_lines() -> list[str]:
    def flag(name: str) -> str:
        return "SET" if os.environ.get(name, "").strip() else "MISSING"

    chat_state = "MISSING"
    if AUTHORIZED_CHAT_ID:
        cleaned = AUTHORIZED_CHAT_ID.lstrip("-")
        chat_state = "SET (numeric)" if cleaned.isdigit() else "INVALID (ቁጥር ብቻ መሆን አለበት)"

    cookies_file = "EXISTS" if Path("cookies.json").exists() else "MISSING"
    q_state = (
        "GitHub Zero-Drive (clawreel-queue) ✅"
        if (QUEUE_MODE != "drive" and is_github_queue_configured())
        else f"{QUEUE_MODE} (fallback Drive)"
    )
    return [
        f"TELEGRAM_BOT_TOKEN: {flag('TELEGRAM_BOT_TOKEN')}",
        f"TELEGRAM_CHAT_ID: {chat_state}",
        f"Queue Mode: {q_state}",
        f"AISTUDIO_COOKIES_JSON (Brain): {flag('AISTUDIO_COOKIES_JSON')}",
        f"COLAB_COOKIES_JSON: {flag('COLAB_COOKIES_JSON')} (cookies.json: {cookies_file})",
        f"COLAB_NOTEBOOK_URL: {flag('COLAB_NOTEBOOK_URL')} (optional — auto GitHub URL)",
        f"GEMINI_API_KEYS (Backup): {len(get_gemini_api_keys())} key(s)",
        f"HF_TOKEN (Thumbnails): {flag('HF_TOKEN')} | THUMBNAIL_API_KEY: {flag('THUMBNAIL_API_KEY')}",
        f"Runtime: Direct Python (No OpenClaw) | Bridge: {BRIDGE_MODE}",
        f"Models ({len(router.models)}): {', '.join(router.models) or 'EMPTY'}",
    ]


def log_startup_diagnostics() -> None:
    log.info("=== ClawReel Zero-Drive Startup Diagnostics ===")
    log.info("Commit: %s | Branch: %s | Auto-Update: %s (%ss)", current_commit_short(), detect_git_branch(), AUTO_UPDATE_ENABLED, UPDATE_CHECK_SEC)
    for line in env_checklist_lines():
        log.info("  %s", line)
    log.info("===============================================")


def uptime_text() -> str:
    elapsed = max(0, int(time.time() - ACTION_START_EPOCH))
    mins, secs = divmod(elapsed, 60)
    hrs, mins = divmod(mins, 60)
    return f"{hrs}h {mins}m {secs}s"


async def safe_reply(update: Update | None, text: str, html_mode: bool = True) -> None:
    if not update or not update.effective_message:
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
                    await update.effective_message.reply_text(chunk, disable_web_page_preview=True)
                except TelegramError as exc2:
                    log.error("Plain reply failed: %s", exc2)
            else:
                log.error("Reply failed: %s", exc)
        except TelegramError as exc:
            log.error("Reply failed: %s", exc)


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
                reply_markup=MAIN_KEYBOARD,
            )
        except Forbidden as exc:
            ok = False
            log.error("STARTUP MESSAGE BLOCKED (%s). Open @%s and press START.", type(exc).__name__, bot_username or "your_bot")
        except BadRequest:
            if html_mode:
                try:
                    await app.bot.send_message(chat_id=AUTHORIZED_CHAT_ID, text=chunk, disable_web_page_preview=True)
                    continue
                except TelegramError:
                    pass
            ok = False
        except TelegramError as exc:
            ok = False
            log.error("STARTUP MESSAGE ERROR (%s): %s", type(exc).__name__, exc)
    return ok


async def check_auth(update: Update) -> bool:
    chat = update.effective_chat
    chat_id = str(chat.id) if chat else "unknown"
    text = (update.effective_message.text or "") if update.effective_message else ""
    log.info("Incoming update from chat_id=%s text=%r", chat_id, text[:80])
    if not AUTHORIZED_CHAT_ID or (chat and chat_id == AUTHORIZED_CHAT_ID):
        return True
    await safe_reply(
        update,
        "⚠️ <b>ያልተመዘገበ Chat ID</b>\n"
        f"👤 የአንተ ID: <code>{esc(chat_id)}</code>\n\n"
        "GitHub → <b>Settings → Secrets → Actions → TELEGRAM_CHAT_ID</b> ላይ አስገባው።",
    )
    return False


def save_state(reloaded_from: str = "", changed_files: list[str] | None = None) -> None:
    payload: dict = {
        "models": router.models,
        "active_index": router.active_index,
        "last_job_id": last_job_id,
        "pending_package": pending_package,
        "quality_preset": quality_preset,
        "last_aistudio_url": last_aistudio_url,
    }
    if reloaded_from:
        payload["reloaded_from"] = reloaded_from
        payload["changed_files"] = changed_files or []
    STATE_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def restore_state() -> None:
    global last_job_id, pending_package, reloaded_info, quality_preset, last_aistudio_url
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
        last_aistudio_url = str(data.get("last_aistudio_url") or "")
        saved_q = str(data.get("quality_preset", "")).strip().lower()
        if saved_q in QUALITY_PRESETS:
            quality_preset = saved_q
        if data.get("reloaded_from"):
            reloaded_info = {
                "from": data["reloaded_from"],
                "files": data.get("changed_files", []),
            }
            save_state()
    except Exception as exc:
        log.warning("Warning restoring state: %s", exc)


def check_and_apply_git_update(force: bool = False) -> dict:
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
    if not new_sha or new_sha == old_sha or (not force and last_bad_sha == new_sha):
        if new_sha == old_sha:
            last_bad_sha = None
        return {"updated": False, "sha": old_sha, "branch": branch}
    diff_res = run_cmd(["git", "diff", "--name-only", "HEAD", f"origin/{branch}"], timeout=15)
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
            return {"updated": False, "error": f"Syntax error in {new_sha} — rolled back to {old_sha}:\n{chk.stderr.strip()[:350]}"}
    last_bad_sha = None
    if "requirements.txt" in changed_files:
        run_cmd([sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"], timeout=180)
    return {"updated": True, "branch": branch, "old_sha": old_sha, "new_sha": new_sha, "changed_files": changed_files}


def format_browser_error_html(title: str, res: dict) -> str:
    lines = [f"⚠️ <b>{esc(title)}</b>", "━━━━━━━━━━━━━━━━━━━━"]
    lines.append(f"<pre>{esc(str(res.get('reason', 'Unknown error'))[:1000])}</pre>")
    cd = res.get("cookieDiag")
    if isinstance(cd, dict):
        lines.append(
            f"🍪 Cookies: <code>{cd.get('loaded', 0)}/{cd.get('total', 0)}</code> loaded"
            + (f" | rejected: <code>{cd.get('rejectedCount', 0)}</code>" if cd.get("rejectedCount") else "")
        )
        missing = cd.get("missingAuthCookies") or []
        if missing:
            lines.append(f"❗ Missing: <code>{esc(', '.join(missing[:6]))}</code>")
    if res.get("url"):
        lines.append(f"🔗 <code>{esc(str(res['url'])[:200])}</code>")
    c_errs = res.get("consoleErrors") or []
    if c_errs:
        lines.append("<b>Console Errors:</b>\n<pre>" + esc("\n".join(str(e) for e in c_errs[-3:])[:500]) + "</pre>")
    return "\n".join(lines)


async def send_inline_link(update: Update, text_html: str, button_label: str, url: str) -> None:
    if not update.effective_message or not url:
        await safe_reply(update, text_html)
        return
    markup = InlineKeyboardMarkup([[InlineKeyboardButton(button_label, url=url)]])
    try:
        await update.effective_message.reply_text(
            text_html[:3900],
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
            reply_markup=markup,
        )
    except TelegramError as exc:
        log.error("Failed to send inline button message: %s", exc)
        await safe_reply(update, text_html + f"\n{esc(url)}")


async def send_screenshot(update: Update, path: str, caption: str) -> None:
    if path and Path(path).exists() and update.effective_message:
        try:
            with open(path, "rb") as img:
                await update.effective_message.reply_photo(photo=img, caption=caption[:1000])
            return
        except TelegramError as exc:
            log.error("Failed to send screenshot: %s", exc)
    await safe_reply(update, caption)


async def send_audio_file(update: Update, path: str, caption: str) -> bool:
    if path and Path(path).exists() and update.effective_message:
        try:
            with open(path, "rb") as aud:
                await update.effective_message.reply_audio(audio=aud, caption=caption[:1000])
            return True
        except TelegramError as exc:
            log.error("Failed to send audio: %s", exc)
    return False


async def report_colab_result(update: Update, title: str, res: dict) -> None:
    await send_screenshot(update, res.get("screenshot", ""), res.get("reason", title))
    if not res.get("ok"):
        err_html = format_browser_error_html(title, res)
        nb_url = str(res.get("notebookUrl") or "").strip()
        if not nb_url:
            nb_url, _ = resolve_colab_notebook_url(None)
        if nb_url:
            await send_inline_link(
                update,
                err_html + "\n\n💡 <i>በስልክህ Zero-Drive Colab-ን 1 ጊዜ ለመክፈት ከታች ያለውን button ተጫን!</i>",
                "🚀 Open Zero-Drive Colab",
                nb_url,
            )
        else:
            await safe_reply(update, err_html)


def build_greeting_text(compact: bool = False) -> str:
    sha = current_commit_short()
    auto_badge = f"ON ({UPDATE_CHECK_SEC}s)" if AUTO_UPDATE_ENABLED else "OFF"
    cookie_badge = "READY ✅" if has_cookie_creds() else "MISSING ⚠️"
    queue_badge = "GitHub Zero-Drive ✅" if (QUEUE_MODE != "drive" and is_github_queue_configured()) else "Drive"
    header = (
        "🎬 <b>ClawReel Zero-Drive ዝግጁ ነው!</b>\n"
        "<i>ያለ OpenClaw · ያለ Google Drive · AI Studio Cookies እንደ አንጎል 👋</i>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 <b>Bot</b> · <code>@{esc(bot_username or 'clawreel')}</code>\n"
        f"🏷 <b>Version</b> · <code>{esc(sha)}</code>\n"
        f"📤 <b>Queue</b> · <code>{esc(queue_badge)}</code>\n"
        f"🍪 <b>Cookies (Brain)</b> · <code>{cookie_badge}</code>\n"
        f"🔑 <b>Backup API Keys</b> · <code>{len(get_gemini_api_keys())}</code>\n"
        f"🎞 <b>Quality</b> · <code>{esc(quality_preset)}</code>\n"
        f"🔄 <b>Auto-Update</b> · <code>{esc(auto_badge)}</code>\n"
        f"⏱ <b>Uptime</b> · <code>{esc(uptime_text())}</code>"
    )
    if compact:
        return header + "\n━━━━━━━━━━━━━━━━━━━━\n💡 ከታች ያሉትን <b>Buttons</b> ተጫን ወይም ርዕስ / YouTube link / ጥያቄ ላክ!"
    return (
        header
        + "\n\n📋 <b>ትእዛዞች</b>\n"
        "  ├ /video &lt;ርዕስ&gt; — 3D Video (Zero-Drive → Colab T4)\n"
        "  ├ /voice &lt;ጽሁፍ&gt; — Voice Generator (Cookie / edge-tts)\n"
        "  ├ /chat &lt;ጥያቄ&gt; — AI Studio Cookie chat\n"
        "  ├ /newchat · /reload · /health — Session መቆጣጠሪያ\n"
        "  ├ /thumb &lt;prompt&gt; — AI Thumbnail\n"
        "  ├ /clip &lt;youtube_url&gt; — YouTube ትንተና\n"
        "  ├ /runall · /run · /shot — Colab መቆጣጠሪያ\n"
        "  └ /quality · /status · /diag · /update · /stop"
    )


async def cmd_start(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    await safe_reply(update, build_greeting_text(compact=False))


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
            f"🎞 <code>{esc(quality_preset)}</code> — {esc(QUALITY_PRESETS[quality_preset]['desc'])}",
        )
        return
    lines = "\n".join(
        f"  • <code>{esc(k)}</code>{' ✅' if k == quality_preset else ''} — {esc(v['desc'])}"
        for k, v in QUALITY_PRESETS.items()
    )
    await safe_reply(
        update,
        "🎞 <b>Render Quality & Speed</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        f"{lines}\n\n💡 <code>/quality fast-real</code> | <code>/quality ultra-real</code> | <code>/quality turbo</code>",
    )


async def cmd_diag(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    chat_id = update.effective_chat.id if update.effective_chat else "unknown"
    checklist = "\n".join(f"  • <code>{esc(line)}</code>" for line in env_checklist_lines())
    await safe_reply(
        update,
        "🩺 <b>ClawReel Zero-Drive Diagnostics</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 <b>Bot</b> · <code>@{esc(bot_username or 'unknown')}</code> | 👤 <code>{esc(chat_id)}</code>\n"
        f"🏷 <b>Version</b> · <code>{esc(current_commit_short())}</code> ({esc(detect_git_branch())})\n"
        f"⏱ <b>Uptime</b> · <code>{esc(uptime_text())}</code>\n\n"
        f"🔐 <b>Config Checklist</b>\n{checklist}\n\n"
        f"🚨 <b>Last Error</b> · <code>{esc(last_error or 'None ✅')}</code>",
    )


async def cmd_models(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    await safe_reply(update, f"🧠 <b>Backup API Models</b>\n<pre>{esc(router.status_report())}</pre>")


async def cmd_api_models(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    try:
        models = list_live_api_models()
        lines = "\n".join(f"  • <code>{esc(m)}</code>" for m in models[:45])
        await safe_reply(update, f"🌐 <b>Live Gemini API Models</b>\n{lines}")
    except Exception as exc:
        await safe_reply(update, f"❌ <b>Failed to list models</b>\n<pre>{esc(format_error(exc, 'api_models'))}</pre>")


async def cmd_set_models(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    try:
        updated = router.set_models(" ".join(ctx.args))
        save_state()
        await safe_reply(update, f"✅ <b>Updated ({len(updated)} models)</b>\n<pre>{esc(router.status_report())}</pre>")
    except Exception as exc:
        await safe_reply(update, f"❌ <b>Model update error</b>\n<pre>{esc(format_error(exc, 'set_models'))}</pre>")


async def cmd_runall(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    await safe_reply(update, "🚀 <i>Zero-Drive Colab-ን በራሴ ፈልጌ Run all እየተጫንኩ ነው...</i>")
    try:
        res = await asyncio.to_thread(open_colab_with_cookies, None, "cookies.json", True, last_job_id or "")
        await report_colab_result(update, "Colab Run all Error", res)
    except Exception as exc:
        await safe_reply(update, f"❌ <b>Colab Run all error</b>\n<pre>{esc(format_error(exc, 'runall'))}</pre>")


async def cmd_shot(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    await safe_reply(update, "📸 <i>Google Colab-ን በ cookie ከፍቼ screenshot በማምጣት ላይ ነኝ...</i>")
    try:
        res = await asyncio.to_thread(open_colab_with_cookies, None, "cookies.json", False, "")
        await report_colab_result(update, "Colab Screenshot Error", res)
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
        await safe_reply(update, f"✅ ቀድሞውኑ በአዲሱ version (<code>{esc(current_commit_short())}</code>) ላይ ነህ!")
        return
    changed = res.get("changed_files", [])
    save_state(reloaded_from=res["old_sha"], changed_files=changed)
    exit_code = RELOAD_EXIT_CODE
    await safe_reply(
        update,
        f"🔄 <b>አዲስ ለውጥ ተገኘ!</b> <code>{esc(res['old_sha'])}</code> → <code>{esc(res['new_sha'])}</code>\n"
        f"{format_files_html(changed)}\n⏳ <i>ሳይቋረጥ እየተዘመንኩ ነው...</i>",
    )
    stop_event.set()


async def cmd_status(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    job_info = "No job dispatched yet."
    if last_job_id:
        try:
            q, _q_label = _get_queue()
            job_info = json.dumps(q.get_status(last_job_id), indent=2)
        except Exception as exc:
            job_info = f"Job {last_job_id} — Queue error: {format_error(exc, 'status')}"
    await safe_reply(
        update,
        "📊 <b>ClawReel Zero-Drive Status</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        f"🏷 <b>Version</b> · <code>{esc(current_commit_short())}</code> ({esc(detect_git_branch())})\n"
        f"⏱ <b>Uptime</b> · <code>{esc(uptime_text())}</code>\n"
        f"📤 <b>Queue Mode</b> · <code>{esc(QUEUE_MODE)}</code>\n"
        f"🚨 <b>Last Error</b> · <code>{esc(last_error or 'None')}</code>\n\n"
        f"🎞 <b>Last Job</b>\n<pre>{esc(job_info)}</pre>",
    )


async def _dispatch_pending_package(update: Update) -> None:
    global last_job_id
    if not pending_package:
        await safe_reply(update, "ℹ️ ዝግጁ ርዕስ የለም — <b>🎬 3D Video</b> button ተጫን ወይም ርዕስ ላክ።")
        return

    try:
        q, q_label = _get_queue()
        last_job_id = q.enqueue(pending_package)
        save_state()
        nb_url, _ = resolve_colab_notebook_url(None)
        msg = (
            f"✅ <b>2/2 · ወደ {esc(q_label)} ተልኳል!</b>\n"
            f"🆔 <code>{esc(last_job_id)}</code>\n"
            "🖥️ Colab T4 GPU (<b>ያለ Google Drive!</b>) በ 5 ሰከንድ ውስጥ render ይጀምራል።"
        )
        if nb_url:
            await send_inline_link(update, msg, "🚀 Open Zero-Drive Colab", nb_url)
        else:
            await safe_reply(update, msg)
    except Exception as exc:
        await safe_reply(update, f"⚠️ <b>Queue enqueue error</b>\n<pre>{esc(format_error(exc, 'queue_enqueue'))}</pre>")

    if BRIDGE_MODE in ("hybrid", "playwright") or has_cookie_creds():
        try:
            res = await asyncio.to_thread(open_colab_with_cookies, None, "cookies.json", True, last_job_id or "")
            if res.get("ok"):
                await send_screenshot(update, res.get("screenshot", ""), res.get("reason", "Colab opened"))
            else:
                await report_colab_result(update, "Colab Auto-Open Status", res)
        except Exception as exc:
            await safe_reply(update, f"⚠️ <b>Playwright auto-open error</b>\n<pre>{esc(format_error(exc, 'playwright'))}</pre>")


async def cmd_run(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    await _dispatch_pending_package(update)


async def cmd_stop(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global exit_code
    if not await check_auth(update):
        return
    STOP_FLAG.write_text("stopped_by_user", encoding="utf-8")
    exit_code = 0
    await safe_reply(
        update,
        f"👋 <b>ደህና ሁን!</b> ClawReel ቆሟል። (Total Uptime: <code>{esc(uptime_text())}</code>)",
    )
    stop_event.set()


async def _exec_aistudio(update: Update, action: str, label: str, new_chat: bool = False, **kwargs) -> dict:
    global last_aistudio_url
    session_url = "" if new_chat else last_aistudio_url
    res = await asyncio.to_thread(run_aistudio_action, action=action, session_url=session_url, **kwargs)
    if res.get("sessionUrl"):
        last_aistudio_url = str(res["sessionUrl"])
        save_state()
    if not res.get("ok"):
        await send_screenshot(update, res.get("screenshot", ""), res.get("reason", label))
        await safe_reply(update, format_browser_error_html(label, res))
    return res


async def _run_ai_chat(update: Update, prompt: str, new_chat: bool = False) -> None:
    prompt = prompt.strip()
    if not prompt:
        await safe_reply(update, "💬 ጥያቄህን ወይም ትእዛዝህን ጻፍልኝ!")
        return
    await safe_reply(update, "🧠 <i>AI Studio Cookies (Brain) ላይ እየጠየቅኩ ነው...</i>")
    try:
        res = await _exec_aistudio(update, "chat", "AI Studio Cookie Chat Error", new_chat=new_chat, prompt=prompt, wait_sec=40)
        if res.get("ok"):
            reply_txt = str(res.get("responseText") or "").strip() or res.get("reason", "Done")
            await safe_reply(update, f"🤖 <b>AI Studio</b>\n━━━━━━━━━━━━━━━━━━━━\n{esc(reply_txt[:3600])}")
            return
    except Exception as exc:
        await safe_reply(update, f"⚠️ <b>AI Studio Cookie Exception</b>\n<pre>{esc(format_error(exc, 'aistudio_chat'))}</pre>")

    try:
        model_used, data_out = await asyncio.to_thread(
            router.run_json,
            f"Answer the user clearly and helpfully (matching their language — Amharic or English). "
            f'Return JSON with key {{"reply": "<your full answer>"}}.\n\nUser request:\n{prompt}',
        )
        reply_backup = str(data_out.get("reply") or json.dumps(data_out, ensure_ascii=False)).strip()
        await safe_reply(update, f"🔁 <b>API Backup ({esc(model_used)})</b>\n━━━━━━━━━━━━━━━━━━━━\n{esc(reply_backup[:3600])}")
    except Exception as exc2:
        await safe_reply(update, f"❌ <b>API Backup Failed</b>\n<pre>{esc(format_error(exc2, 'api_chat_backup'))}</pre>")


async def _run_voice_gen(update: Update, text: str) -> None:
    text = text.strip()
    if not text:
        await safe_reply(update, "🎙 ድምጽ የሚሆነውን ጽሁፍ ላክልኝ (ምሳሌ፡ <code>/voice ሰላም እንዴት ነህ</code>)!")
        return
    await safe_reply(update, "🎙 <i>Voice በAI Studio Cookies (+ edge-tts backup) እያዘጋጀሁ ነው...</i>")
    try:
        res = await asyncio.to_thread(run_aistudio_action, action="voice", prompt=text, session_url="", wait_sec=35)
        audio_path = res.get("audioPath") or res.get("fallbackAudioPath") or ""
        provider = res.get("provider") or res.get("fallbackProvider") or "voice"
        if audio_path:
            sent = await send_audio_file(update, audio_path, f"🎙 {provider}")
            if sent and not res.get("ok"):
                await safe_reply(update, f"ℹ️ AI Studio Cookie ባለመገኘቱ <b>{esc(provider)}</b> backup ተጠቅሜያለሁ።")
            return
        await send_screenshot(update, res.get("screenshot", ""), res.get("reason", "Voice error"))
        await safe_reply(update, format_browser_error_html("Voice Generator Error", res))
    except Exception as exc:
        await safe_reply(update, f"❌ <b>Voice error</b>\n<pre>{esc(format_error(exc, 'voice'))}</pre>")


async def _run_thumbnail_gen(update: Update, prompt: str) -> None:
    prompt = prompt.strip()
    if not prompt:
        await safe_reply(update, "🖼 የThumbnail መግለጫ ጻፍልኝ!")
        return
    await safe_reply(update, "🖼 <i>AI Thumbnail እየሰራሁ ነው (HF FLUX / Imagen / Free)...</i>")
    try:
        res = await asyncio.to_thread(generate_thumbnail, prompt=prompt, aspect_ratio="16:9")
        if res.get("ok") and res.get("path"):
            await send_screenshot(update, res["path"], f"🖼 AI Thumbnail ({res.get('provider')} / {res.get('model')}) · {res.get('sizeKb')} KB")
            return
        await safe_reply(update, f"⚠️ <b>Thumbnail AI Error</b>\n<pre>{esc(str(res.get('error', 'Failed'))[:1200])}</pre>")
    except Exception as exc:
        await safe_reply(update, f"❌ <b>Thumbnail error</b>\n<pre>{esc(format_error(exc, 'thumbnail'))}</pre>")


async def _run_youtube_clip(update: Update, url: str, custom_prompt: str = "") -> None:
    m = YOUTUBE_URL_RE.search(url or "")
    yt_url = m.group(0) if m else ""
    if not yt_url:
        await safe_reply(update, "✂️ ትክክለኛ የ YouTube link ላክልኝ!")
        return
    prompt = (
        custom_prompt.strip()
        or "Analyze this YouTube video clearly in Amharic: summary, key lessons, and 3 best viral clip moments with timestamps."
    )
    await safe_reply(update, "✂️ <i>YouTube ሊንኩን በ AI Studio Cookies እየተነተንኩ ነው...</i>")
    try:
        res = await _exec_aistudio(update, "video", "AI Studio Video Analysis Error", new_chat=True, prompt=prompt, youtube_url=yt_url, wait_sec=45)
        if res.get("ok"):
            reply_txt = str(res.get("responseText") or "").strip() or res.get("reason", "Done")
            await send_screenshot(update, res.get("screenshot", ""), "✂️ AI Studio Video Analysis")
            await safe_reply(update, f"🎬 <b>YouTube ትንተና (Cookie)</b>\n━━━━━━━━━━━━━━━━━━━━\n{esc(reply_txt[:3600])}")
            return
    except Exception as exc:
        await safe_reply(update, f"⚠️ <b>Cookie Video Exception</b>\n<pre>{esc(format_error(exc, 'aistudio_video'))}</pre>")

    try:
        data = await asyncio.to_thread(analyze_youtube_podcast, yt_url, router, "", "", None, 3, "Amharic", custom_prompt)
        await safe_reply(update, f"🔁 <b>YouTube ትንተና (API Backup)</b>\n<pre>{esc(json.dumps(data, ensure_ascii=False, indent=2)[:3500])}</pre>")
    except Exception as exc2:
        await safe_reply(update, f"❌ <b>YouTube Analysis Failed</b>\n<pre>{esc(format_error(exc2, 'clip_backup'))}</pre>")


async def _run_3d_video_pipeline(update: Update, topic: str, auto_dispatch: bool = True) -> None:
    global pending_package
    topic = topic.strip()
    if not topic:
        await safe_reply(update, "🎬 <b>የ 3D Animation ርዕስህን ጻፍልኝ</b> (ምሳሌ፡ «ስለ አክሱም ሐውልት ታሪክ»)!")
        return

    await safe_reply(
        update,
        "⚙️ <b>1/2 · 3D Script & Blender 4.2 ኮድ በማዘጋጀት ላይ...</b>\n"
        "🧠 <i>Primary Brain: AI Studio Cookies (Zero-Drive → Colab T4 GPU)</i>",
    )
    fallback_notes: list[str] = []

    def on_fallback(failed: str, nxt: str, err: str) -> None:
        fallback_notes.append(f"Rotated: {failed} → {nxt} ({err[:80]})")

    try:
        pkg, ais_res = await asyncio.to_thread(
            generate_package_via_aistudio, topic, router, quality_preset, on_fallback, False
        )
        await send_screenshot(update, ais_res.get("screenshot", ""), "🍪 AI Studio Cookie built 3D package!")
    except Exception as ais_exc:
        fallback_notes.append(f"AI Studio cookie skipped ({str(ais_exc)[:110]}) → API Backup")
        await safe_reply(
            update,
            "⚠️ <b>AI Studio Cookie Fallback</b>\n"
            f"<pre>{esc(str(ais_exc)[:600])}</pre>\n"
            "<i>ወደ API Backup ቀይሬ 3D package እያዘጋጀሁ ነው...</i>",
        )
        try:
            pkg = await asyncio.to_thread(generate_package, topic, router, on_fallback, quality_preset)
        except Exception as exc:
            await safe_reply(
                update,
                "❌ <b>3D Generation failed (Cookies + API)</b>\n"
                f"<pre>{esc(format_error(exc, 'generate_package'))}</pre>",
            )
            return

    pending_package = pkg
    save_state()
    note_block = (
        "🔀 <b>Fallback</b>\n" + "\n".join(f"  • <code>{esc(n)}</code>" for n in fallback_notes) + "\n\n"
        if fallback_notes
        else ""
    )
    ep = pkg.get("editPlan", {})
    await safe_reply(
        update,
        note_block
        + "✅ <b>Video Package ዝግጁ ነው!</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        f"🎬 <b>{esc(pkg.get('title', topic))}</b>\n"
        f"🧠 <b>Brain</b> · <code>{esc(pkg.get('modelUsed', 'unknown'))}</code>\n"
        f"🎞 <b>Scenes</b> · <code>{len(pkg.get('scenes', []))}</code> | <code>{esc(quality_preset)}</code>\n"
        f"📐 <b>Output</b> · <code>{esc(ep.get('resolution', '1080x1920'))} @ {esc(ep.get('fps', 24))}fps</code>",
    )
    if auto_dispatch:
        await _dispatch_pending_package(update)


async def cmd_video(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if await check_auth(update):
        await _run_3d_video_pipeline(update, " ".join(ctx.args), auto_dispatch=True)


async def cmd_voice(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if await check_auth(update):
        await _run_voice_gen(update, " ".join(ctx.args))


async def cmd_chat(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if await check_auth(update):
        await _run_ai_chat(update, " ".join(ctx.args), new_chat=False)


async def cmd_newchat(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    await safe_reply(update, "🆕 <i>አዲስ AI Studio chat እየከፈትኩ ነው...</i>")
    try:
        res = await _exec_aistudio(update, "new_chat", "AI Studio New Chat Error", new_chat=True)
        if res.get("ok"):
            await send_screenshot(update, res.get("screenshot", ""), "🆕 Fresh AI Studio chat ready!")
    except Exception as exc:
        await safe_reply(update, f"❌ <b>New Chat error</b>\n<pre>{esc(format_error(exc, 'newchat'))}</pre>")


async def cmd_reload(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    await safe_reply(update, "🔄 <i>AI Studio session reload እያደረግኩ ነው...</i>")
    try:
        res = await _exec_aistudio(update, "reload", "AI Studio Reload Error", new_chat=False)
        if res.get("ok"):
            await send_screenshot(update, res.get("screenshot", ""), res.get("reason", "AI Studio reloaded"))
    except Exception as exc:
        await safe_reply(update, f"❌ <b>Reload error</b>\n<pre>{esc(format_error(exc, 'reload'))}</pre>")


async def cmd_health(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    await safe_reply(update, "🩺 <i>AI Studio cookie login status እየፈተሽኩ ነው...</i>")
    try:
        res = await _exec_aistudio(update, "health", "AI Studio Health Error", new_chat=False)
        if res.get("ok"):
            await send_screenshot(update, res.get("screenshot", ""), res.get("reason", "Cookie health OK ✅"))
    except Exception as exc:
        await safe_reply(update, f"❌ <b>Health check error</b>\n<pre>{esc(format_error(exc, 'health'))}</pre>")


async def cmd_thumb(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if await check_auth(update):
        await _run_thumbnail_gen(update, " ".join(ctx.args))


async def cmd_clip(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if await check_auth(update):
        raw = " ".join(ctx.args)
        await _run_youtube_clip(update, raw, YOUTUBE_URL_RE.sub("", raw).strip())


def _strip_voice_prefix(text: str) -> str:
    cleaned = re.sub(
        r"^(?:please\s+)?(?:generate\s+voice|voice\s+generate|voice|tts|speak|ድም[ጽፅ]\s*ፍጠር|ድም[ጽፅ]|አንብብልኝ)\s*[:\-–]?\s*",
        "",
        text.strip(),
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s*(?:አርግልኝ|ስጠኝ|ፍጠርልኝ|አንብብልኝ)$", "", cleaned.strip()).strip()


def _detect_intent(text: str) -> str:
    low = text.lower().strip()
    if YOUTUBE_URL_RE.search(text):
        return "clip"
    if any(k in low for k in (
        "run all", "runall", "cloud run", "colab run", "colob run",
        "run colab", "run cloud", "colab ክፈት", "open colab", "ክላውድ ራን",
    )):
        return "runall"
    if any(k in low for k in ("new chat", "አዲስ chat", "አዲስ ቻት")):
        return "newchat"
    if low in ("reload", "refresh") or "ai reload" in low:
        return "reload"
    if any(k in low for k in ("screenshot", "ስክሪንሾት", "shot")):
        return "shot"
    if low in ("health", "cookie check", "check cookie"):
        return "health"
    if low in ("status", "ሁኔታ"):
        return "status"
    if low in ("diag", "ምርመራ"):
        return "diag"
    if low in ("update", "አዘምን"):
        return "update"
    if low in ("stop", "አቁም"):
        return "stop"
    if any(k in low for k in ("voice", "ድምጽ", "ድምፅ", "አንብብልኝ", "tts", "speak")):
        return "voice"
    if any(k in low for k in ("thumbnail", "ታምብኔል", "thumb")):
        return "thumb"
    if any(k in low for k in ("3d", "animation", "ቪዲዮ", "blender", "ብሌንደር")):
        return "video"
    return "chat"


async def handle_topic(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global pending_action
    if not await check_auth(update):
        return
    if not update.effective_message or not update.effective_message.text:
        return
    text = update.effective_message.text.strip()
    if not text:
        return

    instant_buttons = {
        "⚡ Colab Run all": cmd_runall,
        "📊 Status": cmd_status,
        "🆕 AI New Chat": cmd_newchat,
        "🔄 AI Reload": cmd_reload,
        "📸 Screenshot": cmd_shot,
        "🩺 Health": cmd_health,
        "🩺 Diag": cmd_diag,
        "🔄 Update": cmd_update,
        "🛑 Stop": cmd_stop,
    }
    if text in instant_buttons:
        pending_action = ""
        await instant_buttons[text](update, ctx)
        return

    prompt_buttons = {
        "🎬 3D Video": ("video", "🎬 <b>የ 3D Animation ርዕስህን ጻፍልኝ</b> (ምሳሌ፡ «ስለ አክሱም ሐውልት ታሪክ»)!"),
        "💬 AI Chat": ("chat", "💬 <b>የፈለከውን ጥያቄ / ትእዛዝ ጻፍልኝ</b> — በAI Studio Cookies (እንደ አንጎል) እመልስልሃለሁ!"),
        "🎙 Voice Gen": ("voice", "🎙 <b>ድምጽ የሚሆነውን ጽሁፍ ጻፍልኝ</b> (AI Studio Cookie / edge-tts)!"),
        "🖼 Thumbnail": ("thumb", "🖼 <b>የThumbnail መግለጫ ጻፍልኝ</b>!"),
        "✂️ Podcast Clip": ("clip", "✂️ <b>የ YouTube link ላክልኝ</b> — በAI Studio Cookies ተንትኜ እሰጥሃለሁ!"),
    }
    if text in prompt_buttons:
        pending_action, msg = prompt_buttons[text]
        await safe_reply(update, msg)
        return

    if pending_action:
        act = pending_action
        pending_action = ""
        if act == "video":
            await _run_3d_video_pipeline(update, text, auto_dispatch=True)
        elif act == "voice":
            await _run_voice_gen(update, text)
        elif act == "thumb":
            await _run_thumbnail_gen(update, text)
        elif act == "clip":
            await _run_youtube_clip(update, text, YOUTUBE_URL_RE.sub("", text).strip())
        else:
            await _run_ai_chat(update, text, new_chat=False)
        return

    intent = _detect_intent(text)
    if intent == "clip":
        await _run_youtube_clip(update, text, YOUTUBE_URL_RE.sub("", text).strip())
    elif intent == "voice":
        await _run_voice_gen(update, _strip_voice_prefix(text) or text)
    elif intent == "thumb":
        await _run_thumbnail_gen(update, text)
    elif intent == "video":
        await _run_3d_video_pipeline(update, text, auto_dispatch=True)
    elif intent in ("runall", "newchat", "reload", "shot", "health", "status", "diag", "update", "stop"):
        await {
            "runall": cmd_runall,
            "newchat": cmd_newchat,
            "reload": cmd_reload,
            "shot": cmd_shot,
            "health": cmd_health,
            "status": cmd_status,
            "diag": cmd_diag,
            "update": cmd_update,
            "stop": cmd_stop,
        }[intent](update, ctx)
    else:
        await _run_ai_chat(update, text, new_chat=False)


async def on_telegram_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    err = context.error
    if err is None:
        return
    if isinstance(err, Conflict):
        log.error("Conflict: another ClawReel bot instance is polling the same TELEGRAM_BOT_TOKEN!")
        return
    detail = format_error(err, "telegram_error")
    if isinstance(update, Update) and update.effective_message:
        await safe_reply(update, f"❌ <b>Bot error</b>\n<pre>{esc(detail)}</pre>")


async def git_auto_updater(app: Application) -> None:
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
            await send_admin_message(app, f"⚠️ <b>Auto-Update Rollback</b>\n<pre>{esc(res['error'])}</pre>")
            continue
        if res.get("updated"):
            changed = res.get("changed_files", [])
            save_state(reloaded_from=res["old_sha"], changed_files=changed)
            exit_code = RELOAD_EXIT_CODE
            await send_admin_message(
                app,
                f"🔄 <b>አዲስ ለውጥ ተገኝቷል</b> <code>{esc(res['old_sha'])}</code> → <code>{esc(res['new_sha'])}</code>\n"
                f"{format_files_html(changed)}\n⏳ <i>ሳይቋረጥ እየተዘመንኩ ነው...</i>",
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
            await send_admin_message(app, "⏳ <b>የ 6 ሰዓት GitHub ገደብ ደርሷል</b> — ወደ አዲስ run እያስተላለፍኩ ነው...")
            stop_event.set()


async def main() -> None:
    global bot_username
    log_startup_diagnostics()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        log.critical("FATAL: TELEGRAM_BOT_TOKEN is missing!")
        sys.exit(FATAL_CONFIG_EXIT_CODE)

    restore_state()
    app = Application.builder().token(token).build()
    for name, handler in (
        ("start", cmd_start),
        ("help", cmd_start),
        ("video", cmd_video),
        ("voice", cmd_voice),
        ("chat", cmd_chat),
        ("newchat", cmd_newchat),
        ("reload", cmd_reload),
        ("health", cmd_health),
        ("thumb", cmd_thumb),
        ("clip", cmd_clip),
        ("quality", cmd_quality),
        ("diag", cmd_diag),
        ("models", cmd_models),
        ("api_models", cmd_api_models),
        ("set_models", cmd_set_models),
        ("run", cmd_run),
        ("runall", cmd_runall),
        ("colab_run", cmd_runall),
        ("cloud_run", cmd_runall),
        ("shot", cmd_shot),
        ("update", cmd_update),
        ("status", cmd_status),
        ("stop", cmd_stop),
    ):
        app.add_handler(CommandHandler(name, handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_topic))
    app.add_error_handler(on_telegram_error)

    try:
        await app.initialize()
        me = await app.bot.get_me()
        bot_username = me.username or ""
        log.info("Telegram token VERIFIED! Connected as @%s (id=%s)", bot_username, me.id)
    except InvalidToken as exc:
        log.critical("FATAL: TELEGRAM_BOT_TOKEN is INVALID: %s", exc)
        sys.exit(FATAL_CONFIG_EXIT_CODE)
    except Exception as exc:
        log.critical("FATAL: Telegram API connection failed: %s", exc)
        sys.exit(1)

    try:
        await app.bot.set_my_commands([BotCommand(c["command"], c["description"]) for c in BOT_MENU_COMMANDS])
    except Exception as exc:
        log.warning("Could not register menu commands: %s", exc)

    await app.start()
    await app.updater.start_polling(drop_pending_updates=False)
    log.info("Telegram polling STARTED (Zero-Drive + AI Studio Cookie Brain)...")

    if reloaded_info:
        await send_admin_message(
            app,
            f"✅ <b>ሳይቋረጥ ተዘምኜ ተመልሻለሁ!</b> <code>{esc(reloaded_info['from'])}</code> → <code>{esc(current_commit_short())}</code>\n"
            f"{format_files_html(reloaded_info.get('files', []))}\n⏱ <code>{esc(uptime_text())}</code>",
        )
    else:
        await send_admin_message(app, build_greeting_text(compact=True))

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
