"""ClawReel — 100% Telegram-Controlled GitHub Actions Bot (Pure Python).

Features:
- Friendly Amharic greeting on startup and /start
- Multi-model fallback queue supplied at launch or updated via /set_models
- Google Colab Playwright cookie bridge (+ Drive Queue backup)
- Live zero-downtime hot self-update when new file changes are pushed to GitHub
  (preserves models, pending job, and active state; never drops cookies.json)
- Runs continuously until the authorized user sends /stop in Telegram
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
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

router = ModelRouter()
pending_package: dict | None = None
last_job_id: str | None = None
reloaded_info: dict | None = None
last_bad_sha: str | None = None
stop_event = asyncio.Event()
exit_code = 0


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


def is_authorized(update: Update) -> bool:
    if not AUTHORIZED_CHAT_ID:
        return True
    chat = update.effective_chat
    return bool(chat and str(chat.id) == AUTHORIZED_CHAT_ID)


def uptime_text() -> str:
    elapsed = max(0, int(time.time() - ACTION_START_EPOCH))
    mins, secs = divmod(elapsed, 60)
    hrs, mins = divmod(mins, 60)
    return f"{hrs}h {mins}m {secs}s"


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
            # Clear reload marker after consuming it once
            save_state()
    except Exception as exc:
        print(f"[ClawReel] Warning restoring state: {exc}", file=sys.stderr)


def check_and_apply_git_update(force: bool = False) -> dict:
    """Fetches GitHub origin and safely pulls new commits without killing cookies.json."""
    global last_bad_sha
    if not Path(".git").exists():
        return {"updated": False, "reason": "Not a git repository."}

    branch = detect_git_branch()
    old_sha = current_commit_short()

    fetch = run_cmd(["git", "fetch", "origin", branch, "--quiet"], timeout=30)
    if fetch.returncode != 0:
        return {"updated": False, "reason": f"git fetch failed: {fetch.stderr.strip()[:120]}"}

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

    # Reset tracked files to origin/<branch> (gitignored cookies.json & state remain safe!)
    reset = run_cmd(["git", "reset", "--hard", f"origin/{branch}"], timeout=30)
    if reset.returncode != 0:
        return {"updated": False, "reason": f"git reset failed: {reset.stderr.strip()[:120]}"}

    # Verify Python syntax before reloading so a typo doesn't break the live bot
    py_files = [f for f in changed_files if f.endswith(".py") and Path(f).exists()]
    if py_files:
        chk = run_cmd([sys.executable, "-m", "py_compile", *py_files], timeout=20)
        if chk.returncode != 0:
            # Roll back immediately to keep the live bot healthy and skip re-alerting this SHA!
            last_bad_sha = new_sha
            run_cmd(["git", "reset", "--hard", old_sha], timeout=20)
            return {
                "updated": False,
                "error": f"Syntax error in new commit ({new_sha}) — rolled back to {old_sha}:\n{chk.stderr.strip()[:300]}",
            }

    last_bad_sha = None

    # Auto-install Python packages if requirements.txt changed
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
    if path and Path(path).exists():
        with open(path, "rb") as img:
            await update.message.reply_photo(photo=img, caption=caption[:1000])
    else:
        await update.message.reply_text(caption)


def build_greeting_text() -> str:
    sha = current_commit_short()
    auto_line = (
        f"Auto-Update: ON (every {UPDATE_CHECK_SEC}s)"
        if AUTO_UPDATE_ENABLED
        else "Auto-Update: OFF"
    )
    return (
        "ሰላም! እንኳን በደህና መጣህ — ClawReel ዝግጁ ነው!\n\n"
        f"Version: {sha}\n"
        f"Active Model: {router.current_model or 'None'}\n"
        f"Fallback Queue: {', '.join(router.models) or 'Empty'}\n"
        f"Bridge Mode: {BRIDGE_MODE}\n"
        f"{auto_line}\n"
        f"Uptime: {uptime_text()}\n\n"
        "ትእዛዞች:\n"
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
    if not is_authorized(update):
        return
    await update.message.reply_text(build_greeting_text())


async def cmd_models(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        return
    await update.message.reply_text("ClawReel Model Fallback Queue:\n" + router.status_report())


async def cmd_api_models(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        return
    try:
        models = list_live_api_models()
        lines = [f"- {m}" for m in models[:45]]
        await update.message.reply_text(
            "Live Gemini API Models:\n"
            + "\n".join(lines)
            + "\n\nSet queue with:\n/set_models m1, m2, m3"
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
            f"Updated fallback queue ({len(updated)} models):\n" + router.status_report()
        )
    except Exception as exc:
        await update.message.reply_text(str(exc))


async def cmd_shot(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        return
    await update.message.reply_text("Google Colab-ን በ cookie ከፍቼ screenshot በማምጣት ላይ ነኝ...")
    res = await asyncio.to_thread(open_colab_with_cookies, None, "cookies.json", False, "")
    await send_screenshot(update, res.get("screenshot", ""), res.get("reason", "Screenshot finished"))


async def cmd_update(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global exit_code
    if not is_authorized(update):
        return
    await update.message.reply_text("GitHub ላይ አዲስ ለውጥ በመፈተሽ ላይ ነኝ...")
    res = await asyncio.to_thread(check_and_apply_git_update, True)
    if res.get("error"):
        await update.message.reply_text(res["error"])
        return
    if not res.get("updated"):
        await update.message.reply_text(
            f"ቀድሞውኑ በአዲሱ version ({current_commit_short()}) ላይ ነህ! {res.get('reason', '')}".strip()
        )
        return

    changed = res.get("changed_files", [])
    save_state(reloaded_from=res["old_sha"], changed_files=changed)
    exit_code = RELOAD_EXIT_CODE
    files_preview = ", ".join(changed[:6]) or "files"
    await update.message.reply_text(
        f"አዲስ ለውጥ ተገኘ ({res['old_sha']} → {res['new_sha']})\n"
        f"ፋይሎች: {files_preview}\n"
        "ሳይቋረጥ እራሴን በ 1 ሰከንድ እያዘመንኩ ነው..."
    )
    stop_event.set()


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
        f"ClawReel Status\n"
        f"Version: {current_commit_short()} ({detect_git_branch()})\n"
        f"Uptime: {uptime_text()}\n"
        f"Bridge: {BRIDGE_MODE}\n"
        f"Auto-Update: {'ON' if AUTO_UPDATE_ENABLED else 'OFF'} ({UPDATE_CHECK_SEC}s)\n"
        f"Models:\n{router.status_report()}\n\n"
        f"Last Job:\n{job_info}"
    )


async def cmd_run(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global last_job_id
    if not is_authorized(update):
        return
    if not pending_package:
        await update.message.reply_text("ዝግጁ ርዕስ የለም — መጀመሪያ የ YouTube ርዕስ ላክልኝ።")
        return

    try:
        q = DriveQueue()
        last_job_id = q.enqueue(pending_package)
        save_state()
        await update.message.reply_text(f"Job {last_job_id} ወደ Google Drive (clawreel_jobs/) ተልኳል።")
    except Exception as exc:
        await update.message.reply_text(f"Drive enqueue warning: {exc}")

    if BRIDGE_MODE in ("hybrid", "playwright"):
        await update.message.reply_text("Google Colab-ን በ Playwright + cookies.json እየከፈትኩ ነው...")
        res = await asyncio.to_thread(
            open_colab_with_cookies, None, "cookies.json", True, last_job_id or ""
        )
        await send_screenshot(update, res.get("screenshot", ""), res.get("reason", ""))
        if not res.get("ok"):
            await update.message.reply_text(
                "Drive Queue backup ዝግጁ ነው: ስልክህ Chrome ላይ clawreel_master_render.ipynb ን 1 ጊዜ Run all ተጫን።"
            )
    else:
        await update.message.reply_text(
            "Drive Queue ዝግጁ ነው። clawreel_master_render.ipynb ን 1 ጊዜ Run all ተጫን።"
        )


async def cmd_stop(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    global exit_code
    if not is_authorized(update):
        return
    STOP_FLAG.write_text("stopped_by_user", encoding="utf-8")
    exit_code = 0
    await update.message.reply_text(
        f"ደህና ሁን! ClawReel GitHub Action በንጽሕና ቆሟል (Uptime: {uptime_text()})። Auto-restart ተዘግቷል።"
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
        f"Script + Blender bpy + Edit Plan በማዘጋጀት ላይ ነኝ ({router.current_model or 'none'})..."
    )
    fallback_notes: list[str] = []

    def on_fallback(failed: str, nxt: str, err: str) -> None:
        fallback_notes.append(f"Rotated: {failed} failed ({err[:90]}) -> trying {nxt}")

    try:
        pkg = await asyncio.to_thread(generate_package, topic, router, on_fallback)
        pending_package = pkg
        save_state()
        note_block = ("\n" + "\n".join(fallback_notes) + "\n") if fallback_notes else ""
        await update.message.reply_text(
            f"{note_block}"
            f"ዝግጁ ነው: {pkg['title']}\n"
            f"Model used: {pkg['modelUsed']}\n"
            f"Scenes: {len(pkg['scenes'])} | Est. render: {pkg['estimatedRenderMinutes']} min\n"
            f"Output: {pkg['editPlan']['resolution']} @ {pkg['editPlan']['fps']}fps ({pkg['editPlan']['aspectRatio']})\n\n"
            "ለመጀመር /run ብለህ ላክ!"
        )
    except Exception as exc:
        await update.message.reply_text(f"Generation failed across all models:\n{exc}")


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
            res = await asyncio.to_thread(check_and_apply_git_update)
        except Exception as exc:
            print(f"[Auto-Update] Check error: {exc}", file=sys.stderr)
            continue

        if res.get("error"):
            if AUTHORIZED_CHAT_ID:
                try:
                    await app.bot.send_message(chat_id=AUTHORIZED_CHAT_ID, text=res["error"])
                except Exception:
                    pass
            continue

        if res.get("updated"):
            changed = res.get("changed_files", [])
            save_state(reloaded_from=res["old_sha"], changed_files=changed)
            exit_code = RELOAD_EXIT_CODE
            files_preview = ", ".join(changed[:6]) or "files"
            if AUTHORIZED_CHAT_ID:
                try:
                    await app.bot.send_message(
                        chat_id=AUTHORIZED_CHAT_ID,
                        text=(
                            f"አዲስ ለውጥ GitHub ላይ ተገኝቷል ({res['old_sha']} → {res['new_sha']})\n"
                            f"ፋይሎች: {files_preview}\n"
                            "ሳይቋረጥ እራሴን በማዘመን ላይ ነኝ..."
                        ),
                    )
                except Exception:
                    pass
            stop_event.set()
            return


async def runtime_watchdog(app: Application) -> None:
    global exit_code
    while not stop_event.is_set():
        await asyncio.sleep(20)
        if time.time() - ACTION_START_EPOCH >= MAX_RUNTIME_SEC:
            save_state()
            exit_code = HANDOFF_EXIT_CODE
            if AUTHORIZED_CHAT_ID:
                try:
                    await app.bot.send_message(
                        chat_id=AUTHORIZED_CHAT_ID,
                        text="የ 6 ሰዓት GitHub ገደብ ደርሷል — ሳይቋረጥ ወደ አዲስ run እያስተላለፍኩ ነው...",
                    )
                except Exception:
                    pass
            stop_event.set()


async def main() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        print("TELEGRAM_BOT_TOKEN is missing from GitHub Actions Secrets.", file=sys.stderr)
        sys.exit(1)

    restore_state()

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_start))
    app.add_handler(CommandHandler("models", cmd_models))
    app.add_handler(CommandHandler("api_models", cmd_api_models))
    app.add_handler(CommandHandler("set_models", cmd_set_models))
    app.add_handler(CommandHandler("run", cmd_run))
    app.add_handler(CommandHandler("shot", cmd_shot))
    app.add_handler(CommandHandler("update", cmd_update))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("stop", cmd_stop))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_topic))

    await app.initialize()
    await app.start()
    await app.updater.start_polling(drop_pending_updates=True)

    if AUTHORIZED_CHAT_ID:
        try:
            if reloaded_info:
                files_preview = ", ".join(reloaded_info.get("files", [])[:6]) or "updates"
                await app.bot.send_message(
                    chat_id=AUTHORIZED_CHAT_ID,
                    text=(
                        f"ሰላም! ሳይቋረጥ በአዲሱ ኮድ ({reloaded_info['from']} → {current_commit_short()}) "
                        f"ተዘምኜ ተመልሻለሁ!\n"
                        f"የተቀየሩ ፋይሎች: {files_preview}\n"
                        f"Active Model: {router.current_model or 'None'} | Uptime: {uptime_text()}"
                    ),
                )
            else:
                await app.bot.send_message(
                    chat_id=AUTHORIZED_CHAT_ID,
                    text=build_greeting_text(),
                )
        except Exception:
            pass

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
