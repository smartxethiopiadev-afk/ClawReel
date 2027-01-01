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
import json
import logging
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

from telegram import Update
from telegram.error import BadRequest, Conflict, Forbidden, InvalidToken, TelegramError
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from clawreel.colab_cookie_bridge import open_colab_with_cookies
from clawreel.director import generate_package, list_live_api_models
from clawreel.drive_queue import DriveQueue
from clawreel.model_router import ModelRouter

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
stop_event = asyncio.Event()
exit_code = 0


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


async def safe_reply(update: Update | None, text: str) -> None:
    if not update or not update.effective_message:
        log.warning("safe_reply called without effective_message; text=%s", text[:200])
        return
    chunks = [text[i : i + 3900] for i in range(0, max(1, len(text)), 3900)]
    for chunk in chunks:
        try:
            await update.effective_message.reply_text(chunk)
        except TelegramError as exc:
            log.error("Failed to send Telegram reply: %s: %s", type(exc).__name__, exc)


async def send_admin_message(app: Application, text: str) -> bool:
    if not AUTHORIZED_CHAT_ID:
        log.warning("TELEGRAM_CHAT_ID is empty — skipping proactive startup message.")
        return False
    chunks = [text[i : i + 3900] for i in range(0, max(1, len(text)), 3900)]
    ok = True
    for chunk in chunks:
        try:
            await app.bot.send_message(chat_id=AUTHORIZED_CHAT_ID, text=chunk)
        except Forbidden as exc:
            ok = False
            log.error(
                "STARTUP MESSAGE BLOCKED (%s). Fix: Telegram ላይ @%s ን ከፍተህ START ተጫን! Detail: %s",
                type(exc).__name__,
                bot_username or "your_bot",
                exc,
            )
        except BadRequest as exc:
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
        "⚠️ የዚህ Telegram chat መታወቂያ (TELEGRAM_CHAT_ID) አልተመዘገበም።\n"
        f"የአንተ Chat ID: {chat_id}\n\n"
        "GitHub Settings → Secrets → TELEGRAM_CHAT_ID ላይ ይህን ቁጥር አስገብተህ Action-ኡን እንደገና ጀምር።",
    )
    return False


def save_state(reloaded_from: str = "", changed_files: list[str] | None = None) -> None:
    payload: dict = {
        "models": router.models,
        "active_index": router.active_index,
        "last_job_id": last_job_id,
        "pending_package": pending_package,
    }
    if reloaded_from:
        payload["reloaded_from"] = reloaded_from
        payload["changed_files"] = changed_files or []
    STATE_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def restore_state() -> None:
    global last_job_id, pending_package, reloaded_info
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


def build_greeting_text() -> str:
    sha = current_commit_short()
    auto_line = (
        f"Auto-Update: ON (every {UPDATE_CHECK_SEC}s)"
        if AUTO_UPDATE_ENABLED
        else "Auto-Update: OFF"
    )
    return (
        "ሰላም! እንኳን በደህና መጣህ — ClawReel ዝግጁ ነው!\n\n"
        f"Bot: @{bot_username or 'clawreel'}\n"
        f"Version: {sha}\n"
        f"Active Model: {router.current_model or 'None (በ /set_models አስገባ)'}\n"
        f"Fallback Queue: {', '.join(router.models) or 'Empty'}\n"
        f"Bridge Mode: {BRIDGE_MODE}\n"
        f"{auto_line}\n"
        f"Uptime: {uptime_text()}\n\n"
        "ትእዛዞች:\n"
        "/start — ሰላምታና መመሪያ\n"
        "/diag — Secrets & ስህተት ፍተሻ\n"
        "/models — የ fallback ሞዴሎች ዝርዝር\n"
        "/api_models — ቀጥታ API ሞዴሎች\n"
        "/set_models m1, m2 — ሞዴሎችን ቀይር\n"
        "/run — Colab በ cookie ከፍተህ ሥራ ጀምር\n"
        "/shot — የ Colab screenshot አምጣ\n"
        "/update — አዲስ ለውጥ GitHub ላይ ፈትሽና አዘምን\n"
        "/status — የ Job ሁኔታና uptime\n"
        "/stop — GitHub Action-ኡን አሁን አቁም\n\n"
        "ወይም የምትፈልገውን የ YouTube ርዕስ በቀጥታ ላክልኝ!"
    )


async def cmd_start(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    await safe_reply(update, build_greeting_text())


async def cmd_diag(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    chat_id = update.effective_chat.id if update.effective_chat else "unknown"
    report = (
        f"🩺 ClawReel Diagnostics\n"
        f"Bot: @{bot_username or 'unknown'}\n"
        f"Your Chat ID: {chat_id}\n"
        f"Version: {current_commit_short()} ({detect_git_branch()})\n"
        f"Uptime: {uptime_text()}\n\n"
        + "\n".join(env_checklist_lines())
        + f"\n\nLast Error: {last_error or 'None ✅'}"
    )
    await safe_reply(update, report)


async def cmd_models(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    await safe_reply(update, "ClawReel Model Fallback Queue:\n" + router.status_report())


async def cmd_api_models(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    try:
        models = list_live_api_models()
        lines = [f"- {m}" for m in models[:45]]
        await safe_reply(
            update,
            "Live Gemini API Models:\n"
            + "\n".join(lines)
            + "\n\nSet queue with:\n/set_models m1, m2, m3",
        )
    except Exception as exc:
        await safe_reply(update, f"❌ Failed to list models:\n{format_error(exc, 'api_models')}")


async def cmd_set_models(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    raw = " ".join(ctx.args)
    try:
        updated = router.set_models(raw)
        save_state()
        await safe_reply(
            update,
            f"✅ Updated fallback queue ({len(updated)} models):\n" + router.status_report(),
        )
    except Exception as exc:
        await safe_reply(update, f"❌ Model update error:\n{format_error(exc, 'set_models')}")


async def cmd_shot(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_auth(update):
        return
    if BRIDGE_MODE == "drive-queue":
        await safe_reply(
            update,
            "⚠️ አሁን በ `drive-queue` mode ላይ ነህ — Chromium አልተጫነም።\n"
            "Screenshot ለማግኘት Action-ኡን በ `hybrid` ወይም `playwright` ጀምረው።",
        )
        return
    await safe_reply(update, "Google Colab-ን በ cookie ከፍቼ screenshot በማምጣት ላይ ነኝ...")
    try:
        res = await asyncio.to_thread(open_colab_with_cookies, None, "cookies.json", False, "")
        await send_screenshot(update, res.get("screenshot", ""), res.get("reason", "Screenshot finished"))
    except Exception as exc:
        await safe_reply(update, f"❌ Screenshot error:\n{format_error(exc, 'shot')}")


async def cmd_update(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global exit_code
    if not await check_auth(update):
        return
    await safe_reply(update, "GitHub ላይ አዲስ ለውጥ በመፈተሽ ላይ ነኝ...")
    try:
        res = await asyncio.to_thread(check_and_apply_git_update, True)
    except Exception as exc:
        await safe_reply(update, f"❌ Update error:\n{format_error(exc, 'update')}")
        return

    if res.get("error"):
        await safe_reply(update, f"⚠️ {res['error']}")
        return
    if not res.get("updated"):
        await safe_reply(
            update,
            f"ቀድሞውኑ በአዲሱ version ({current_commit_short()}) ላይ ነህ! {res.get('reason', '')}".strip(),
        )
        return

    changed = res.get("changed_files", [])
    save_state(reloaded_from=res["old_sha"], changed_files=changed)
    exit_code = RELOAD_EXIT_CODE
    files_preview = ", ".join(changed[:6]) or "files"
    await safe_reply(
        update,
        f"አዲስ ለውጥ ተገኘ ({res['old_sha']} → {res['new_sha']})\n"
        f"ፋይሎች: {files_preview}\n"
        "ሳይቋረጥ እራሴን በ 1 ሰከንድ እያዘመንኩ ነው...",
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
            job_info = f"Job {last_job_id} — Drive status error:\n{format_error(exc, 'status')}"
    await safe_reply(
        update,
        f"ClawReel Status\n"
        f"Version: {current_commit_short()} ({detect_git_branch()})\n"
        f"Uptime: {uptime_text()}\n"
        f"Bridge: {BRIDGE_MODE}\n"
        f"Auto-Update: {'ON' if AUTO_UPDATE_ENABLED else 'OFF'} ({UPDATE_CHECK_SEC}s)\n"
        f"Last Error: {last_error or 'None'}\n\n"
        f"Models:\n{router.status_report()}\n\n"
        f"Last Job:\n{job_info}",
    )


async def cmd_run(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global last_job_id
    if not await check_auth(update):
        return
    if not pending_package:
        await safe_reply(update, "ዝግጁ ርዕስ የለም — መጀመሪያ የ YouTube ርዕስ ላክልኝ።")
        return

    try:
        q = DriveQueue()
        last_job_id = q.enqueue(pending_package)
        save_state()
        await safe_reply(update, f"✅ Job {last_job_id} ወደ Google Drive (clawreel_jobs/) ተልኳል።")
    except Exception as exc:
        await safe_reply(update, f"⚠️ Drive enqueue error:\n{format_error(exc, 'drive_enqueue')}")

    if BRIDGE_MODE in ("hybrid", "playwright"):
        await safe_reply(update, "Google Colab-ን በ Playwright + cookies.json እየከፈትኩ ነው...")
        try:
            res = await asyncio.to_thread(
                open_colab_with_cookies, None, "cookies.json", True, last_job_id or ""
            )
            await send_screenshot(update, res.get("screenshot", ""), res.get("reason", ""))
            if not res.get("ok"):
                await safe_reply(
                    update,
                    "Drive Queue backup ዝግጁ ነው: ስልክህ Chrome ላይ clawreel_master_render.ipynb ን 1 ጊዜ Run all ተጫን።",
                )
        except Exception as exc:
            await safe_reply(update, f"❌ Playwright error:\n{format_error(exc, 'playwright')}")
    else:
        await safe_reply(
            update,
            "Drive Queue ዝግጁ ነው። clawreel_master_render.ipynb ን 1 ጊዜ Run all ተጫን።",
        )


async def cmd_stop(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global exit_code
    if not await check_auth(update):
        return
    STOP_FLAG.write_text("stopped_by_user", encoding="utf-8")
    exit_code = 0
    await safe_reply(
        update,
        f"ደህና ሁን! ClawReel GitHub Action በንጽሕና ቆሟል (Uptime: {uptime_text()})። Auto-restart ተዘግቷል።",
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
        f"Script + Blender bpy + Edit Plan በማዘጋጀት ላይ ነኝ ({router.current_model or 'none'})...",
    )
    fallback_notes: list[str] = []

    def on_fallback(failed: str, nxt: str, err: str) -> None:
        fallback_notes.append(f"Rotated: {failed} failed ({err[:90]}) -> trying {nxt}")

    try:
        pkg = await asyncio.to_thread(generate_package, topic, router, on_fallback)
        pending_package = pkg
        save_state()
        note_block = ("\n" + "\n".join(fallback_notes) + "\n") if fallback_notes else ""
        await safe_reply(
            update,
            f"{note_block}"
            f"✅ ዝግጁ ነው: {pkg['title']}\n"
            f"Model used: {pkg['modelUsed']}\n"
            f"Scenes: {len(pkg['scenes'])} | Est. render: {pkg['estimatedRenderMinutes']} min\n"
            f"Output: {pkg['editPlan']['resolution']} @ {pkg['editPlan']['fps']}fps ({pkg['editPlan']['aspectRatio']})\n\n"
            "ለመጀመር /run ብለህ ላክ!",
        )
    except Exception as exc:
        await safe_reply(
            update,
            f"❌ Generation failed across all models:\n{format_error(exc, 'generate_package')}",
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
        await safe_reply(update, f"❌ Bot error:\n{detail}")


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
            await send_admin_message(app, f"⚠️ Auto-Update rollback:\n{res['error']}")
            continue

        if res.get("updated"):
            changed = res.get("changed_files", [])
            save_state(reloaded_from=res["old_sha"], changed_files=changed)
            exit_code = RELOAD_EXIT_CODE
            files_preview = ", ".join(changed[:6]) or "files"
            await send_admin_message(
                app,
                f"አዲስ ለውጥ GitHub ላይ ተገኝቷል ({res['old_sha']} → {res['new_sha']})\n"
                f"ፋይሎች: {files_preview}\n"
                "ሳይቋረጥ እራሴን በማዘመን ላይ ነኝ...",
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
                "የ 6 ሰዓት GitHub ገደብ ደርሷል — ሳይቋረጥ ወደ አዲስ run እያስተላለፍኩ ነው...",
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

    await app.start()
    # Keep pending updates so /start sent while GitHub Actions was booting is NOT dropped
    await app.updater.start_polling(drop_pending_updates=False)
    log.info("Telegram polling STARTED and listening for messages...")

    if reloaded_info:
        files_preview = ", ".join(reloaded_info.get("files", [])[:6]) or "updates"
        await send_admin_message(
            app,
            f"ሰላም! ሳይቋረጥ በአዲሱ ኮድ ({reloaded_info['from']} → {current_commit_short()}) "
            f"ተዘምኜ ተመልሻለሁ!\n"
            f"የተቀየሩ ፋይሎች: {files_preview}\n"
            f"Active Model: {router.current_model or 'None'} | Uptime: {uptime_text()}",
        )
    else:
        sent = await send_admin_message(app, build_greeting_text())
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
