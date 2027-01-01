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

from clawreel.aistudio_bridge import run_aistudio_action, run_aistudio_prompt
from clawreel.colab_cookie_bridge import open_colab_with_cookies
from clawreel.director import (
    QUALITY_PRESETS,
    generate_package,
    generate_package_via_aistudio,
    list_live_api_models,
)
from clawreel.drive_queue import DriveQueue
from clawreel.github_queue import GitHubQueue, is_github_queue_configured
from clawreel.model_router import ModelRouter, get_gemini_api_keys
from clawreel.telegram_ui import MAIN_KEYBOARD
from clawreel.thumbnail_gen import generate_thumbnail
from clawreel.youtube_clipper import analyze_youtube_podcast

STOP_FLAG = Path(".clawreel_stop")
RELOAD_FLAG = Path(".clawreel_reload")
STATE_FILE = Path("clawreel_state.json")

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
BRIDGE_MODE = os.environ.get("CLAWREEL_BRIDGE_MODE", "hybrid")
QUEUE_MODE = os.environ.get("CLAWREEL_QUEUE_MODE", "github").strip().lower()


def _get_queue():
    if QUEUE_MODE == "drive":
        return DriveQueue(), "Google Drive"
    if is_github_queue_configured():
        return GitHubQueue(), "GitHub Zero-Drive (clawreel-queue)"
    return DriveQueue(), "Google Drive"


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
                "reply_markup": MAIN_KEYBOARD,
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


def send_telegram_inline_button(text: str, button_label: str, button_url: str) -> bool:
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID and button_url):
        return False
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": text[:3900],
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "reply_markup": {
                    "inline_keyboard": [[{"text": button_label, "url": button_url}]]
                },
            },
            timeout=15,
        )
        return resp.ok
    except Exception as exc:
        print(f"Warning: could not send inline link button: {exc}", file=sys.stderr)
        return False


def send_telegram_audio(audio_path: str, caption: str) -> bool:
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID and audio_path and Path(audio_path).exists()):
        return False
    try:
        with open(audio_path, "rb") as aud:
            resp = requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendAudio",
                data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption[:1000]},
                files={"audio": aud},
                timeout=60,
            )
        return resp.ok
    except Exception as exc:
        print(f"Warning: could not upload audio to Telegram: {exc}", file=sys.stderr)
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

    gemini_keys = get_gemini_api_keys()
    return [
        f"TELEGRAM_BOT_TOKEN: {flag('TELEGRAM_BOT_TOKEN')}",
        f"TELEGRAM_CHAT_ID: {chat_state}",
        f"GEMINI_API_KEYS: {len(gemini_keys)} key(s) loaded",
        f"GROQ_API_KEY: {flag('GROQ_API_KEY')}",
        f"OPENROUTER_API_KEY: {flag('OPENROUTER_API_KEY')}",
        f"OPENAI_API_KEY: {flag('OPENAI_API_KEY')}",
        f"GITHUB_TOKEN (GitHub Models): {flag('GITHUB_TOKEN')}",
        f"HF_TOKEN (Hugging Face Thumbnails): {flag('HF_TOKEN')}",
        f"THUMBNAIL_API_KEY: {flag('THUMBNAIL_API_KEY')}",
        f"COLAB_NOTEBOOK_URL: {flag('COLAB_NOTEBOOK_URL')}",
        f"COLAB_COOKIES_JSON: {flag('COLAB_COOKIES_JSON')} (cookies.json: {'EXISTS' if Path('cookies.json').exists() else 'MISSING'})",
        f"AISTUDIO_COOKIES_JSON: {flag('AISTUDIO_COOKIES_JSON')}",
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


def cmd_generate(args: argparse.Namespace) -> int:
    topic = args.topic.strip()
    if not topic:
        print("ERROR: Topic cannot be empty.", file=sys.stderr)
        return 1
    st = load_state()
    router = get_router(st)
    preset = getattr(args, "quality", "") or st.get("quality_preset")
    notes: list[str] = []

    def on_fallback(failed: str, nxt: str, err: str) -> None:
        notes.append(f"Rotated: {failed} failed ({err[:90]}) -> trying {nxt}")

    try:
        via_aistudio = bool(getattr(args, "via_aistudio", False))
        aistudio_fallback_note = ""
        if via_aistudio:
            try:
                pkg, ais_res = generate_package_via_aistudio(
                    topic,
                    router,
                    quality_preset=preset or None,
                    on_fallback=on_fallback,
                )
                send_telegram_photo(
                    ais_res.get("screenshot", ""),
                    "🧠→🍪 API Brain prompt executed in AI Studio!",
                )
            except Exception as ais_exc:
                aistudio_fallback_note = f"AI Studio cookie skipped ({str(ais_exc)[:120]}) -> used API directly"
                notes.append(aistudio_fallback_note)
                send_telegram_text(
                    "⚠️ <b>AI Studio Cookie Fallback</b>\n"
                    f"<pre>{str(ais_exc)[:600]}</pre>\n"
                    "<i>በቀጥታ ወደ API Fallback ቀይሬ 3D package እያዘጋጀሁ ነው...</i>"
                )
                pkg = generate_package(
                    topic,
                    router,
                    on_fallback=on_fallback,
                    quality_preset=preset or None,
                )
        else:
            pkg = generate_package(
                topic,
                router,
                on_fallback=on_fallback,
                quality_preset=preset or None,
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
            "aistudioFallback": aistudio_fallback_note or None,
            "nextStep": "Run `python -u -m clawreel.cli run` to enqueue and launch Colab rendering.",
        }, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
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
        q, q_label = _get_queue()
        job_id = q.enqueue(pkg)
        st["last_job_id"] = job_id
        save_state(st)
        result["jobId"] = job_id
        result["queue"] = q_label
        result["driveQueued"] = True
        print(f"Enqueued job {job_id} via {q_label}.")
        send_telegram_text(
            "📤 <b>2/2 · ወደ Zero-Drive Queue ተልኳል!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🆔 Job · <code>{job_id}</code> ({q_label})\n"
            f"🎬 <b>{pkg.get('title', '')}</b>\n"
            "🖥️ Colab T4 GPU በ 5 ሰከንድ ውስጥ (ያለ Drive!) render ይጀምራል።"
        )
    except Exception as exc:
        err = record_error(exc, "queue-enqueue")
        result["driveQueued"] = False
        result["driveError"] = err
        send_telegram_text(f"⚠️ <b>Queue Error</b>\n<pre>{err[:1400]}</pre>")

    has_colab_creds = bool(
        Path("cookies.json").exists()
        or os.environ.get("COLAB_COOKIES_JSON", "").strip()
        or os.environ.get("AISTUDIO_COOKIES_JSON", "").strip()
    )
    if BRIDGE_MODE in ("hybrid", "playwright") or has_colab_creds:
        try:
            res = open_colab_with_cookies(None, "cookies.json", True, result.get("jobId", ""))
            result["playwright"] = res
            sent_photo = send_telegram_photo(res.get("screenshot", ""), res.get("reason", "Colab status"))
            result["screenshotSentToTelegram"] = sent_photo
            if not res.get("ok"):
                err_html = _format_browser_error_html("Colab Auto-Open Error", res)
                nb_url = str(res.get("notebookUrl") or "").strip()
                if nb_url:
                    send_telegram_inline_button(
                        err_html + "\n\n💡 <i>በስልክህ 1 ጊዜ ለመክፈት ከታች ያለውን button ተጫን!</i>",
                        "🚀 Open Colab Notebook",
                        nb_url,
                    )
                else:
                    send_telegram_text(err_html)
            result["ok"] = bool(res.get("ok") or result.get("driveQueued"))
        except Exception as exc:
            err = record_error(exc, "playwright")
            result["playwright"] = {"ok": False, "reason": err}
            result["ok"] = bool(result.get("driveQueued"))
    else:
        result["ok"] = bool(result.get("driveQueued"))
        result["note"] = "Fast drive-queue active: paste raw JSON into COLAB_COOKIES_JSON for automatic Run all (Colab URL auto-discovers from Drive or GitHub)."

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


def _format_browser_error_html(title: str, res: dict) -> str:
    lines = [f"⚠️ <b>{title}</b>", "━━━━━━━━━━━━━━━━━━━━"]
    lines.append(f"<pre>{str(res.get('reason', 'Unknown error'))[:1000]}</pre>")
    cd = res.get("cookieDiag")
    if isinstance(cd, dict):
        lines.append(
            f"🍪 Cookies: <code>{cd.get('loaded', 0)}/{cd.get('total', 0)}</code> loaded"
            + (f" | rejected: <code>{cd.get('rejectedCount', 0)}</code>" if cd.get("rejectedCount") else "")
        )
        missing = cd.get("missingAuthCookies") or []
        if missing:
            lines.append(f"❗ Missing: <code>{', '.join(missing[:6])}</code>")
    if res.get("url"):
        lines.append(f"🔗 <code>{str(res['url'])[:200]}</code>")
    c_errs = res.get("consoleErrors") or []
    if c_errs:
        lines.append("<b>Console Errors:</b>\n<pre>" + "\n".join(str(e) for e in c_errs[-3:])[:500] + "</pre>")
    return "\n".join(lines)


def cmd_colab_run(_args: argparse.Namespace) -> int:
    st = load_state()
    job_id = st.get("last_job_id", "")
    try:
        res = open_colab_with_cookies(None, "cookies.json", True, job_id)
        sent_photo = send_telegram_photo(res.get("screenshot", ""), res.get("reason", "Colab Run all"))
        res["screenshotSentToTelegram"] = sent_photo
        if res.get("ok"):
            send_telegram_text(
                "🚀 <b>OpenClaw Colab ላይ Run all ተጭኗል!</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"🆔 Job · <code>{job_id or 'listener'}</code>\n"
                f"⚡ Actions · <code>{', '.join(res.get('actions') or ['Control+F9'])}</code>"
            )
        else:
            err_html = _format_browser_error_html("Colab Run all Error", res)
            nb_url = str(res.get("notebookUrl") or "").strip()
            if nb_url:
                send_telegram_inline_button(
                    err_html + "\n\n💡 <i>በስልክህ 1 ጊዜ ለመክፈት ከታች ያለውን button ተጫን!</i>",
                    "🚀 Open Colab Notebook",
                    nb_url,
                )
            else:
                send_telegram_text(err_html)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1
    except Exception as exc:
        err = record_error(exc, "colab-run")
        send_telegram_text(f"❌ <b>Colab Run all Exception</b>\n<pre>{err[:1200]}</pre>")
        return 1


def cmd_shot(_args: argparse.Namespace) -> int:
    try:
        res = open_colab_with_cookies(None, "cookies.json", False, "")
        sent_photo = send_telegram_photo(res.get("screenshot", ""), res.get("reason", "Colab screenshot"))
        res["screenshotSentToTelegram"] = sent_photo
        if not res.get("ok"):
            err_html = _format_browser_error_html("Colab Screenshot Error", res)
            nb_url = str(res.get("notebookUrl") or "").strip()
            if nb_url:
                send_telegram_inline_button(
                    err_html + "\n\n💡 <i>በስልክህ 1 ጊዜ ለመክፈት ከታች ያለውን button ተጫን!</i>",
                    "🚀 Open Colab Notebook",
                    nb_url,
                )
            else:
                send_telegram_text(err_html)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1
    except Exception as exc:
        err = record_error(exc, "shot")
        send_telegram_text(f"❌ <b>Colab Screenshot Exception</b>\n<pre>{err[:1200]}</pre>")
        return 1


def cmd_clip(args: argparse.Namespace) -> int:
    st = load_state()
    router = get_router(st)
    try:
        if getattr(args, "use_cookie", False):
            prompt = (
                args.prompt
                or f"Find the {args.count} most viral 25-60s moments for TikTok/Shorts in Amharic with exact timestamps, hooks, and captions."
            )
            res = run_aistudio_prompt(
                prompt=prompt,
                youtube_url=args.url,
                start_time=args.start,
                end_time=args.end,
                fps=args.fps if args.fps > 0 else None,
            )
            sent_photo = send_telegram_photo(res.get("screenshot", ""), res.get("reason", "AI Studio YouTube Clip"))
            res["screenshotSentToTelegram"] = sent_photo
            if not res.get("ok"):
                send_telegram_text(_format_browser_error_html("AI Studio Cookie Clip Error", res))
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("ok") else 1

        data = analyze_youtube_podcast(
            youtube_url=args.url,
            router=router,
            start_time=args.start,
            end_time=args.end,
            fps=args.fps if args.fps > 0 else None,
            clip_count=args.count,
            lang=args.lang,
            custom_prompt=args.prompt,
        )
        st["last_clip_plan"] = data
        save_state(st)
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        err = record_error(exc, "clip")
        send_telegram_text(f"❌ <b>Podcast Clip Error</b>\n<pre>{err[:1400]}</pre>")
        return 1


def cmd_thumbnail(args: argparse.Namespace) -> int:
    try:
        res = generate_thumbnail(prompt=args.prompt, aspect_ratio=args.aspect)
        if res.get("ok") and res.get("path"):
            caption = (
                f"🖼 AI Thumbnail ({res.get('provider')} / {res.get('model')})\n"
                f"📐 {args.aspect} · {res.get('sizeKb')} KB"
            )
            res["sentToTelegram"] = send_telegram_photo(res["path"], caption)
        else:
            send_telegram_text(f"⚠️ <b>Thumbnail AI Error</b>\n<pre>{str(res.get('error', ''))[:1200]}</pre>")
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1
    except Exception as exc:
        err = record_error(exc, "thumbnail")
        send_telegram_text(f"❌ <b>Thumbnail Exception</b>\n<pre>{err[:1200]}</pre>")
        return 1


def _run_and_report_aistudio(action: str, label: str, **kwargs) -> int:
    st = load_state()
    if kwargs.get("new_chat"):
        session_url = ""
    else:
        session_url = st.get("last_aistudio_url", "")
    kwargs.pop("new_chat", None)
    try:
        res = run_aistudio_action(action=action, session_url=session_url, **kwargs)
        if res.get("sessionUrl"):
            st["last_aistudio_url"] = res["sessionUrl"]
            save_state(st)

        # Send generated voice audio (or fallback voice) directly to Telegram
        audio_file = res.get("audioPath") or res.get("fallbackAudioPath") or ""
        if audio_file:
            prov = res.get("provider") or res.get("fallbackProvider") or "voice"
            res["audioSentToTelegram"] = send_telegram_audio(audio_file, f"🎙 {prov}")

        # Send generated image directly to Telegram
        if res.get("imagePath"):
            res["imageSentToTelegram"] = send_telegram_photo(
                res["imagePath"], "🖼 AI Studio Image Output"
            )

        # Always attach live screenshot on failure, or for inspection commands
        send_shot = (not res.get("ok")) or action in ("new_chat", "reload", "health", "shot", "video")
        if send_shot:
            res["screenshotSentToTelegram"] = send_telegram_photo(
                res.get("screenshot", ""), res.get("reason", label)
            )
        if not res.get("ok"):
            send_telegram_text(_format_browser_error_html(label, res))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1
    except Exception as exc:
        err = record_error(exc, f"aistudio-{action}")
        send_telegram_text(f"❌ <b>{label} Exception</b>\n<pre>{err[:1200]}</pre>")
        return 1


def cmd_aistudio(args: argparse.Namespace) -> int:
    act = "video" if args.youtube_url else "chat"
    return _run_and_report_aistudio(
        act,
        "AI Studio Cookie Error",
        prompt=args.prompt,
        youtube_url=args.youtube_url,
        start_time=args.start,
        end_time=args.end,
        fps=args.fps if args.fps > 0 else None,
        wait_sec=args.wait,
        new_chat=False,
    )


def cmd_aistudio_new(_args: argparse.Namespace) -> int:
    return _run_and_report_aistudio("new_chat", "AI Studio New Chat Error", new_chat=True)


def cmd_aistudio_chat(args: argparse.Namespace) -> int:
    return _run_and_report_aistudio(
        "chat",
        "AI Studio Chat Error",
        prompt=args.prompt,
        wait_sec=args.wait,
        new_chat=bool(args.new),
    )


def cmd_aistudio_video(args: argparse.Namespace) -> int:
    prompt = (
        args.prompt
        or "Analyze this YouTube video clearly in Amharic: key points, summary, and 3 best moments with timestamps."
    )
    return _run_and_report_aistudio(
        "video",
        "AI Studio Video Analysis Error",
        prompt=prompt,
        youtube_url=args.url,
        start_time=args.start,
        end_time=args.end,
        fps=args.fps if args.fps > 0 else None,
        wait_sec=args.wait,
        new_chat=True,
    )


def cmd_aistudio_voice(args: argparse.Namespace) -> int:
    return _run_and_report_aistudio(
        "voice",
        "AI Studio Voice Error",
        prompt=args.text,
        voice_name=args.voice,
        wait_sec=args.wait,
        new_chat=True,
    )


def cmd_aistudio_image(args: argparse.Namespace) -> int:
    return _run_and_report_aistudio(
        "image",
        "AI Studio Image Error",
        prompt=args.prompt,
        wait_sec=args.wait,
        new_chat=True,
    )


def cmd_aistudio_reload(_args: argparse.Namespace) -> int:
    return _run_and_report_aistudio("reload", "AI Studio Reload Error", new_chat=False)


def cmd_aistudio_health(_args: argparse.Namespace) -> int:
    return _run_and_report_aistudio("health", "AI Studio Health Error", new_chat=False)


def cmd_aistudio_shot(_args: argparse.Namespace) -> int:
    return _run_and_report_aistudio("shot", "AI Studio Screenshot Error", new_chat=False)


def cmd_status(_args: argparse.Namespace) -> int:
    st = load_state()
    router = get_router(st)
    job_id = st.get("last_job_id")
    job_status: dict | str = "No job dispatched yet."
    if job_id:
        try:
            q, _q_label = _get_queue()
            job_status = q.get_status(job_id)
        except Exception as exc:
            job_status = f"Queue status error: {type(exc).__name__}: {exc}"

    start_epoch = float(os.environ.get("CLAWREEL_ACTION_START_EPOCH", time.time()))
    elapsed = max(0, int(time.time() - start_epoch))
    mins, secs = divmod(elapsed, 60)
    hrs, mins = divmod(mins, 60)

    colab_hint = None
    if isinstance(job_status, dict) and job_status.get("status") in ("pending", "waiting_for_colab_pickup"):
        colab_hint = (
            "Colab has not picked up this job yet. Open colab/clawreel_master_render.ipynb "
            "on Google Colab (T4 GPU) and run all cells so it polls Drive every 5s."
        )

    print(json.dumps({
        "commit": current_commit_short(),
        "uptime": f"{hrs}h {mins}m {secs}s",
        "bridgeMode": BRIDGE_MODE,
        "activeModel": router.current_model,
        "models": router.models,
        "lastJobId": job_id,
        "jobStatus": job_status,
        "colabHint": colab_hint,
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

    p_gen = sub.add_parser("generate", help="Generate Script + Blender bpy + Edit Plan")
    p_gen.add_argument("--topic", required=True, help="Video topic")
    p_gen.add_argument("--quality", default="", help="Optional preset: turbo, fast-real, ultra-real")
    p_gen.add_argument("--via-aistudio", action="store_true", help="API Brain crafts prompt -> AI Studio Cookies build package")
    p_gen.set_defaults(func=cmd_generate)

    p_run = sub.add_parser("run", help="Enqueue job to Drive and trigger Colab via Playwright cookie bridge")
    p_run.add_argument("--topic", default="", help="Optional topic to generate before running")
    p_run.add_argument("--quality", default="", help="Optional preset: turbo, fast-real, ultra-real")
    p_run.add_argument("--via-aistudio", action="store_true", help="API Brain crafts prompt -> AI Studio Cookies build package")
    p_run.set_defaults(func=cmd_run)

    sub.add_parser("colab-run", help="Open Colab via cookie and trigger Runtime -> Run all automatically").set_defaults(func=cmd_colab_run)
    sub.add_parser("shot", help="Capture live Colab screenshot and send to Telegram").set_defaults(func=cmd_shot)

    p_clip = sub.add_parser("clip", help="Analyze YouTube podcast URL and find viral TikTok/Shorts clips")
    p_clip.add_argument("--url", required=True, help="YouTube video URL")
    p_clip.add_argument("--start", default="", help="Optional start offset e.g. 1m10s")
    p_clip.add_argument("--end", default="", help="Optional end offset e.g. 2m30s")
    p_clip.add_argument("--fps", type=float, default=0.0, help="Optional FPS sampling")
    p_clip.add_argument("--count", type=int, default=3, help="Number of viral clips to extract")
    p_clip.add_argument("--lang", default="Amharic", help="Caption/hook language")
    p_clip.add_argument("--prompt", default="", help="Optional custom analysis prompt")
    p_clip.add_argument("--use-cookie", action="store_true", help="Run via AI Studio browser cookie bridge")
    p_clip.set_defaults(func=cmd_clip)

    p_thumb = sub.add_parser("thumbnail", help="Generate thumbnail with separate AI provider (HF FLUX / Imagen / free)")
    p_thumb.add_argument("--prompt", required=True, help="Thumbnail visual prompt")
    p_thumb.add_argument("--aspect", default="16:9", choices=["16:9", "9:16", "1:1"], help="Aspect ratio")
    p_thumb.set_defaults(func=cmd_thumbnail)

    p_ais = sub.add_parser("aistudio", help="Run prompt in Google AI Studio Playground via account cookies")
    p_ais.add_argument("--prompt", required=True, help="Prompt to send")
    p_ais.add_argument("--youtube-url", default="", help="Optional YouTube URL to attach")
    p_ais.add_argument("--start", default="", help="Optional start offset e.g. 1m10s")
    p_ais.add_argument("--end", default="", help="Optional end offset e.g. 2m30s")
    p_ais.add_argument("--fps", type=float, default=0.0, help="Optional FPS")
    p_ais.add_argument("--wait", type=int, default=35, help="Seconds to wait after Run")
    p_ais.set_defaults(func=cmd_aistudio)

    sub.add_parser("aistudio-new", help="Start a brand-new AI Studio Playground chat").set_defaults(func=cmd_aistudio_new)

    p_ach = sub.add_parser("aistudio-chat", help="Send prompt into AI Studio chat via cookies (continues session)")
    p_ach.add_argument("--prompt", required=True, help="Prompt crafted by OpenClaw brain")
    p_ach.add_argument("--new", action="store_true", help="Start a new chat first")
    p_ach.add_argument("--wait", type=int, default=35, help="Seconds to wait for response")
    p_ach.set_defaults(func=cmd_aistudio_chat)

    p_avid = sub.add_parser("aistudio-video", help="Analyze YouTube URL inside AI Studio Playground via cookies")
    p_avid.add_argument("--url", required=True, help="YouTube video link")
    p_avid.add_argument("--prompt", default="", help="Question/analysis prompt")
    p_avid.add_argument("--start", default="", help="Optional start time e.g. 1m10s")
    p_avid.add_argument("--end", default="", help="Optional end time e.g. 2m30s")
    p_avid.add_argument("--fps", type=float, default=0.0, help="Optional FPS")
    p_avid.add_argument("--wait", type=int, default=45, help="Seconds to wait after Run")
    p_avid.set_defaults(func=cmd_aistudio_video)

    p_avoice = sub.add_parser("aistudio-voice", help="Generate speech via AI Studio cookies (+ edge-tts fallback) and send audio to Telegram")
    p_avoice.add_argument("--text", required=True, help="Text to convert to speech")
    p_avoice.add_argument("--voice", default="", help="Optional fallback edge-tts voice")
    p_avoice.add_argument("--wait", type=int, default=35, help="Seconds to wait")
    p_avoice.set_defaults(func=cmd_aistudio_voice)

    p_aimg = sub.add_parser("aistudio-image", help="Generate image via AI Studio cookies and send to Telegram")
    p_aimg.add_argument("--prompt", required=True, help="Image prompt")
    p_aimg.add_argument("--wait", type=int, default=40, help="Seconds to wait")
    p_aimg.set_defaults(func=cmd_aistudio_image)

    sub.add_parser("aistudio-reload", help="Reload active AI Studio chat page and send health screenshot").set_defaults(func=cmd_aistudio_reload)
    sub.add_parser("aistudio-health", help="Check whether AI Studio cookies are still logged in + screenshot").set_defaults(func=cmd_aistudio_health)
    sub.add_parser("aistudio-shot", help="Capture live AI Studio screenshot and send to Telegram").set_defaults(func=cmd_aistudio_shot)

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
