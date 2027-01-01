"""ClawReel CLI — Tool backend executed by OpenClaw Agent (via SKILL.md + exec tool).

All commands print clear, readable output (and JSON/errors never get swallowed)
so OpenClaw can report exact status and errors back to the user on Telegram.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

import requests

from clawreel.aistudio_cookie_bridge import open_aistudio_with_cookies
from clawreel.colab_cookie_bridge import open_colab_with_cookies
from clawreel.director import QUALITY_PRESETS, generate_package, list_live_api_models
from clawreel.drive_queue import DriveQueue
from clawreel.model_router import VALID_AI_MODES, ModelRouter

STOP_FLAG = Path(".clawreel_stop")
RELOAD_FLAG = Path(".clawreel_reload")
STATE_FILE = Path("clawreel_state.json")

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
BRIDGE_MODE = os.environ.get("CLAWREEL_BRIDGE_MODE", "hybrid")


def load_state() -> dict:
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(data: dict) -> None:
    STATE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def get_router(state: dict | None = None) -> ModelRouter:
    router = ModelRouter()
    st = state if state is not None else load_state()
    saved_models = st.get("models")
    if isinstance(saved_models, list) and saved_models:
        router.models = [str(m) for m in saved_models if m]
        router.active_index = int(st.get("active_index", 0)) % len(router.models)
        router.stats = {
            m: router.stats.get(m, {"ok": 0, "fail": 0, "last_error": ""})
            for m in router.models
        }
    return router


def record_error(err: BaseException, where: str) -> str:
    msg = f"[{where}] {type(err).__name__}: {err}"
    st = load_state()
    st["last_error"] = msg[:500]
    save_state(st)
    print(f"ERROR: {msg}", file=sys.stderr)
    traceback.print_exc(file=sys.stderr)
    return msg


def send_telegram_text(text: str) -> bool:
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        return False
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": text[:3900],
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=15,
        )
        return resp.ok
    except Exception as exc:
        print(f"Warning: could not send Telegram text: {exc}", file=sys.stderr)
        return False


def send_telegram_photo(photo_path: str, caption: str) -> bool:
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID and photo_path and Path(photo_path).exists()):
        return False
    try:
        with open(photo_path, "rb") as img:
            resp = requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto",
                data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption[:1000]},
                files={"photo": img},
                timeout=30,
            )
        return resp.ok
    except Exception as exc:
        print(f"Warning: could not upload screenshot to Telegram: {exc}", file=sys.stderr)
        return False


def current_commit_short() -> str:
    try:
        res = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=10)
        return res.stdout.strip() if res.returncode == 0 else "unknown"
    except Exception:
        return "unknown"


def env_checklist() -> list[str]:
    def flag(name: str) -> str:
        return "SET" if os.environ.get(name, "").strip() else "MISSING"

    chat_state = "MISSING"
    if TELEGRAM_CHAT_ID:
        chat_state = "SET (numeric)" if TELEGRAM_CHAT_ID.lstrip("-").isdigit() else "INVALID (must be numeric ID)"

    return [
        f"TELEGRAM_BOT_TOKEN: {flag('TELEGRAM_BOT_TOKEN')}",
        f"TELEGRAM_CHAT_ID: {chat_state}",
        f"GEMINI_API_KEY: {flag('GEMINI_API_KEY')}",
        f"COLAB_NOTEBOOK_URL: {flag('COLAB_NOTEBOOK_URL')}",
        f"COLAB_COOKIES_B64: {flag('COLAB_COOKIES_B64')} (cookies.json: {'EXISTS' if Path('cookies.json').exists() else 'MISSING'})",
        f"GOOGLE_DRIVE_FOLDER_ID: {flag('GOOGLE_DRIVE_FOLDER_ID')}",
        f"GOOGLE_SERVICE_ACCOUNT_JSON: {flag('GOOGLE_SERVICE_ACCOUNT_JSON')}",
        f"Bridge Mode: {BRIDGE_MODE}",
        f"Git Commit: {current_commit_short()}",
    ]


def cmd_diag(_args: argparse.Namespace) -> int:
    st = load_state()
    router = get_router(st)
    print("ClawReel Diagnostics (OpenClaw Agent Backend)")
    print("\n".join(env_checklist()))
    print("\nModels:")
    print(router.status_report())
    print(f"\nPending Package: {st.get('pending_package', {}).get('title', 'None') if st.get('pending_package') else 'None'}")
    print(f"Last Job ID: {st.get('last_job_id') or 'None'}")
    print(f"Last Error: {st.get('last_error') or 'None'}")
    return 0


def cmd_models(_args: argparse.Namespace) -> int:
    router = get_router()
    print(router.status_report())
    return 0


def cmd_api_models(_args: argparse.Namespace) -> int:
    try:
        models = list_live_api_models()
        print("Live Gemini API Models:")
        for m in models[:50]:
            print(f"- {m}")
        return 0
    except Exception as exc:
        record_error(exc, "api-models")
        return 1


def cmd_set_models(args: argparse.Namespace) -> int:
    st = load_state()
    router = get_router(st)
    try:
        updated = router.set_models(args.models)
        st["models"] = router.models
        st["active_index"] = router.active_index
        save_state(st)
        print(f"Updated fallback queue ({len(updated)} models):")
        print(router.status_report())
        return 0
    except Exception as exc:
        record_error(exc, "set-models")
        return 1


def cmd_quality(args: argparse.Namespace) -> int:
    st = load_state()
    if args.preset:
        preset = args.preset.strip().lower()
        if preset not in QUALITY_PRESETS:
            print(f"ERROR: Invalid preset '{preset}'. Choose one of: {', '.join(QUALITY_PRESETS)}", file=sys.stderr)
            return 1
        st["quality_preset"] = preset
        save_state(st)
    current = st.get("quality_preset", os.environ.get("CLAWREEL_QUALITY_PRESET", "fast-real"))
    print(json.dumps({"activePreset": current, "available": QUALITY_PRESETS}, indent=2))
    return 0


def cmd_ai_mode(args: argparse.Namespace) -> int:
    st = load_state()
    if args.mode:
        mode = args.mode.strip().lower()
        if mode not in VALID_AI_MODES:
            print(f"ERROR: Invalid ai_mode '{mode}'. Choose: {', '.join(VALID_AI_MODES)}", file=sys.stderr)
            return 1
        st["ai_mode"] = mode
        save_state(st)
    current = st.get("ai_mode") or os.environ.get("CLAWREEL_AI_MODE") or (
        "cookie-first" if os.environ.get("CLAWREEL_AISTUDIO_COOKIE_MODE", "false").lower() == "true" else "api-first"
    )
    print(json.dumps({"aiMode": current, "available": list(VALID_AI_MODES)}, indent=2))
    return 0


def cmd_aistudio_shot(_args: argparse.Namespace) -> int:
    try:
        res = open_aistudio_with_cookies(prompt=None, cookies_path="cookies.json")
        sent_photo = send_telegram_photo(res.get("screenshot", ""), res.get("reason", "AI Studio screenshot"))
        res["screenshotSentToTelegram"] = sent_photo
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1
    except Exception as exc:
        record_error(exc, "aistudio-shot")
        return 1


def cmd_generate(args: argparse.Namespace) -> int:
    topic = args.topic.strip()
    if not topic:
        print("ERROR: Topic cannot be empty.", file=sys.stderr)
        return 1
    st = load_state()
    router = get_router(st)
    preset = getattr(args, "quality", "") or st.get("quality_preset")
    ai_mode = st.get("ai_mode") or None
    notes: list[str] = []

    def on_fallback(failed: str, nxt: str, err: str) -> None:
        notes.append(f"Rotated: {failed} failed ({err[:90]}) -> trying {nxt}")

    try:
        pkg = generate_package(
            topic,
            router,
            on_fallback=on_fallback,
            quality_preset=preset or None,
            ai_mode=ai_mode,
        )
        if router.last_aistudio_screenshot:
            send_telegram_photo(
                router.last_aistudio_screenshot,
                f"AI Studio status ({pkg.get('modelUsed')})",
            )
        st["pending_package"] = pkg
        st["models"] = router.models
        st["active_index"] = router.active_index
        st["quality_preset"] = pkg.get("qualityPreset", "fast-real")
        st["last_error"] = ""
        save_state(st)
        if notes:
            print("\n".join(notes))
        ep = pkg.get("editPlan", {})
        send_telegram_text(
            "⚡ <b>1/2 · Script & Blender 4.2 ኮድ ተዘጋጅቷል!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🎬 <b>{pkg.get('title', topic)}</b>\n"
            f"🧠 Model · <code>{pkg.get('modelUsed')}</code> | 🎞 <code>{pkg.get('qualityPreset')}</code>\n"
            f"📐 <code>{ep.get('resolution', '1080x1920')} @ {ep.get('fps', 24)}fps</code>"
        )
        print(json.dumps({
            "ok": True,
            "title": pkg.get("title"),
            "modelUsed": pkg.get("modelUsed"),
            "qualityPreset": pkg.get("qualityPreset"),
            "scenes": len(pkg.get("scenes", [])),
            "estimatedRenderMinutes": pkg.get("estimatedRenderMinutes"),
            "resolution": ep.get("resolution"),
            "fps": ep.get("fps"),
            "aspectRatio": ep.get("aspectRatio"),
            "nextStep": "Run `python -u -m clawreel.cli run` to enqueue and launch Colab rendering.",
        }, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        if router.last_aistudio_screenshot:
            send_telegram_photo(
                router.last_aistudio_screenshot,
                "AI Studio screenshot (cookie diagnostic)",
            )
        err = record_error(exc, "generate")
        send_telegram_text(f"❌ <b>Generation Error</b>\n<pre>{err[:1200]}</pre>")
        return 1


def cmd_run(args: argparse.Namespace) -> int:
    st = load_state()
    pkg = st.get("pending_package")
    if args.topic:
        # Convenience: allow OpenClaw to generate AND run in one single fast command
        gen_rc = cmd_generate(args)
        if gen_rc != 0:
            return gen_rc
        st = load_state()
        pkg = st.get("pending_package")

    if not pkg:
        print("ERROR: No pending video package found. Run generate --topic \"...\" first.", file=sys.stderr)
        return 1

    result: dict = {"ok": False, "title": pkg.get("title"), "bridgeMode": BRIDGE_MODE}
    try:
        q = DriveQueue()
        job_id = q.enqueue(pkg)
        st["last_job_id"] = job_id
        save_state(st)
        result["jobId"] = job_id
        result["driveQueued"] = True
        print(f"Enqueued job {job_id} into Google Drive (clawreel_jobs/).")
        send_telegram_text(
            "📤 <b>2/2 · ወደ Google Colab ተልኳል!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🆔 Job · <code>{job_id}</code>\n"
            f"🎬 <b>{pkg.get('title', '')}</b>\n"
            "🖥️ Colab T4 GPU በ 5 ሰከንድ ውስጥ አንብቦ render ይጀምራል።\n"
            "💡 <i>ሁኔታውን ለማየት «status» ብለህ ጻፍ!</i>"
        )
    except Exception as exc:
        err = record_error(exc, "drive-enqueue")
        result["driveQueued"] = False
        result["driveError"] = err
        send_telegram_text(f"⚠️ <b>Drive Queue Error</b>\n<pre>{err[:1400]}</pre>")

    if BRIDGE_MODE in ("hybrid", "playwright"):
        try:
            res = open_colab_with_cookies(None, "cookies.json", True, result.get("jobId", ""))
            result["playwright"] = res
            sent_photo = send_telegram_photo(res.get("screenshot", ""), res.get("reason", "Colab status"))
            result["screenshotSentToTelegram"] = sent_photo
            result["ok"] = bool(res.get("ok") or result.get("driveQueued"))
        except Exception as exc:
            err = record_error(exc, "playwright")
            result["playwright"] = {"ok": False, "reason": err}
            result["ok"] = bool(result.get("driveQueued"))
    else:
        result["ok"] = bool(result.get("driveQueued"))
        result["note"] = "Fast drive-queue active: Colab T4 GPU picks up the job automatically within 5s."

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


def cmd_shot(_args: argparse.Namespace) -> int:
    if BRIDGE_MODE == "drive-queue":
        print("ERROR: Bridge mode is drive-queue (Chromium not installed). Launch with hybrid or playwright.", file=sys.stderr)
        return 1
    try:
        res = open_colab_with_cookies(None, "cookies.json", False, "")
        sent_photo = send_telegram_photo(res.get("screenshot", ""), res.get("reason", "Colab screenshot"))
        res["screenshotSentToTelegram"] = sent_photo
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1
    except Exception as exc:
        record_error(exc, "shot")
        return 1


def cmd_status(_args: argparse.Namespace) -> int:
    st = load_state()
    router = get_router(st)
    job_id = st.get("last_job_id")
    job_status: dict | str = "No job dispatched yet."
    if job_id:
        try:
            q = DriveQueue()
            job_status = q.get_status(job_id)
        except Exception as exc:
            job_status = f"Drive status error: {type(exc).__name__}: {exc}"

    start_epoch = float(os.environ.get("CLAWREEL_ACTION_START_EPOCH", time.time()))
    elapsed = max(0, int(time.time() - start_epoch))
    mins, secs = divmod(elapsed, 60)
    hrs, mins = divmod(mins, 60)

    print(json.dumps({
        "commit": current_commit_short(),
        "uptime": f"{hrs}h {mins}m {secs}s",
        "bridgeMode": BRIDGE_MODE,
        "activeModel": router.current_model,
        "models": router.models,
        "lastJobId": job_id,
        "jobStatus": job_status,
        "lastError": st.get("last_error") or None,
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_update(_args: argparse.Namespace) -> int:
    from clawreel.openclaw_boot import check_and_apply_git_update

    res = check_and_apply_git_update(force=True)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if res.get("error"):
        return 1
    if res.get("updated"):
        # Signal supervisor/boot loop to refresh OpenClaw skills/config cleanly
        RELOAD_FLAG.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    return 0


def cmd_stop(_args: argparse.Namespace) -> int:
    STOP_FLAG.write_text("stopped_by_user", encoding="utf-8")
    print("STOP signal written (.clawreel_stop). OpenClaw & GitHub Action are shutting down cleanly.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="clawreel-cli", description="ClawReel backend tool for OpenClaw")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("diag", help="Show secrets/config checklist and last error").set_defaults(func=cmd_diag)
    sub.add_parser("models", help="Show configured fallback model queue").set_defaults(func=cmd_models)
    sub.add_parser("api-models", help="List live Gemini API models").set_defaults(func=cmd_api_models)

    p_set = sub.add_parser("set-models", help="Replace model fallback queue")
    p_set.add_argument("models", help="Comma-separated model IDs")
    p_set.set_defaults(func=cmd_set_models)

    p_qual = sub.add_parser("quality", help="View or set render speed/realism preset (turbo, fast-real, ultra-real)")
    p_qual.add_argument("preset", nargs="?", default="", help="Preset name")
    p_qual.set_defaults(func=cmd_quality)

    p_aim = sub.add_parser("ai-mode", help="Switch AI generation mode (cookie-first, api-first, api-only)")
    p_aim.add_argument("mode", nargs="?", default="", help="Mode name")
    p_aim.set_defaults(func=cmd_ai_mode)

    sub.add_parser("aistudio-shot", help="Test opening AI Studio with cookies.json and send screenshot").set_defaults(func=cmd_aistudio_shot)

    p_gen = sub.add_parser("generate", help="Generate Script + Blender bpy + Edit Plan")
    p_gen.add_argument("--topic", required=True, help="Video topic")
    p_gen.add_argument("--quality", default="", help="Optional preset: turbo, fast-real, ultra-real")
    p_gen.set_defaults(func=cmd_generate)

    p_run = sub.add_parser("run", help="Enqueue job to Drive and trigger Colab via Playwright cookie bridge")
    p_run.add_argument("--topic", default="", help="Optional topic to generate before running")
    p_run.add_argument("--quality", default="", help="Optional preset: turbo, fast-real, ultra-real")
    p_run.set_defaults(func=cmd_run)

    sub.add_parser("shot", help="Capture live Colab screenshot and send to Telegram").set_defaults(func=cmd_shot)
    sub.add_parser("status", help="Show active job, model queue, and uptime").set_defaults(func=cmd_status)
    sub.add_parser("update", help="Check GitHub for new changes and apply safely").set_defaults(func=cmd_update)
    sub.add_parser("stop", help="Stop the running GitHub Action cleanly").set_defaults(func=cmd_stop)
    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
