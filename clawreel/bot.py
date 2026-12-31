"""ClawReel — 100% Telegram-Controlled GitHub Actions Bot (Pure Python)."""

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
BRIDGE_MODE = os.environ.get("CLAWREEL_BRIDGE_MODE", "hybrid")
MAX_RUNTIME_SEC = int(os.environ.get("CLAWREEL_MAX_RUNTIME_MIN", "340")) * 60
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
        "ClawReel is ONLINE on GitHub Actions (100% Python).\n\n"
        f"Active Model: {router.current_model or 'None'}\n"
        f"Fallback Queue: {', '.join(router.models) or 'Empty'}\n"
        f"Bridge Mode: {BRIDGE_MODE}\n"
        f"Uptime: {uptime_text()}\n\n"
        "Commands:\n"
        "/models — Show fallback queue & health\n"
        "/api_models — List live Gemini API models\n"
        "/set_models m1, m2 — Replace fallback model list\n"
        "/run — Launch Colab via cookie & dispatch job\n"
        "/shot — Take live Google Colab screenshot\n"
        "/status — Check active job & uptime\n"
        "/stop — Stop this GitHub Action NOW\n\n"
        "Or send any YouTube video topic directly."
    )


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
        f"ClawReel Status\n"
        f"Uptime: {uptime_text()}\n"
        f"Bridge: {BRIDGE_MODE}\n"
        f"Models:\n{router.status_report()}\n\n"
        f"Last Job:\n{job_info}"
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
        await update.message.reply_text(f"Job {last_job_id} uploaded to Drive (clawreel_jobs/).")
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
                "Falling back to Drive Queue backup: open clawreel_master_render.ipynb on Chrome/Phone and tap Run all once."
            )
    else:
        await update.message.reply_text(
            "Drive Queue ready. Open clawreel_master_render.ipynb on Chrome/Phone and tap Run all once."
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
        note_block = ("\n" + "\n".join(fallback_notes) + "\n") if fallback_notes else ""
        await update.message.reply_text(
            f"{note_block}"
            f"Ready: {pkg['title']}\n"
            f"Model used: {pkg['modelUsed']}\n"
            f"Scenes: {len(pkg['scenes'])} | Est. render: {pkg['estimatedRenderMinutes']} min\n"
            f"Output: {pkg['editPlan']['resolution']} @ {pkg['editPlan']['fps']}fps ({pkg['editPlan']['aspectRatio']})\n\n"
            "Reply /run to open Colab via cookie and start rendering."
        )
    except Exception as exc:
        await update.message.reply_text(f"Generation failed across all models:\n{exc}")


async def runtime_watchdog(app: Application) -> None:
    global exit_code
    while not stop_event.is_set():
        await asyncio.sleep(20)
        if time.monotonic() - START_TIME >= MAX_RUNTIME_SEC:
            exit_code = 42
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
                    "ClawReel started on GitHub Actions.\n"
                    f"Models: {', '.join(router.models) or 'None set'}\n"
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
