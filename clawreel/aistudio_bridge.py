"""ClawReel Full Remote Google AI Studio Account Manager (Playwright Cookie Bridge).

Architecture:
- OpenClaw API Router ("Brain") prepares prompts & manages conversation logic.
- This module ("Hands") remotely controls Google AI Studio (`aistudio.google.com`)
  on GitHub Actions using exported raw JSON account cookies (`AISTUDIO_COOKIES_JSON`,
  `COLAB_COOKIES_JSON`, or `cookies.json`), saving mobile data for Telegram-only users.

Supported modes:
- `chat`: Send prompt in the current saved chat URL (or start new chat).
- `new_chat`: Reset session URL and open a fresh Playground chat.
- `video`: Attach a YouTube URL (with optional start/end/FPS) and analyze it.
- `voice`: Open AI Studio Speech Generator, intercept generated audio (`.wav`/`.mp3`)
  or fall back to `edge-tts` if headless download is blocked.
- `image`: Open AI Studio Image Playground, capture generated image (`.png`/`.jpg`).
- `reload`: Reload the active AI Studio page and report session health + screenshot.
- `health`: Check whether cookies are still signed in (no redirect to accounts.google.com).
- `shot`: Capture a live screenshot of the current AI Studio page.

Every failure returns `{ok: False, reason, url, consoleErrors, screenshot}` so OpenClaw
always sends the exact error + live screenshot straight to Telegram.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from clawreel.colab_cookie_bridge import (
    CAPTCHA_SIGNALS,
    STORAGE_STATE_PATH,
    _launch_chromium,
    add_cookies_safely,
    inspect_google_cookies,
    normalize_cookies_for_playwright,
)

AISTUDIO_BASE = "https://aistudio.google.com"
AISTUDIO_NEW_CHAT_URL = f"{AISTUDIO_BASE}/prompts/new_chat"
AISTUDIO_SPEECH_URL = f"{AISTUDIO_BASE}/generate-speech"
AISTUDIO_IMAGE_URL = f"{AISTUDIO_BASE}/prompts/new_image"

DEFAULT_SHOT = "/tmp/clawreel_aistudio.png"
DEFAULT_AUDIO = "/tmp/clawreel_aistudio_voice.mp3"
DEFAULT_IMAGE = "/tmp/clawreel_aistudio_image.png"


def _load_aistudio_cookies(cookies_path: str = "cookies.json") -> list[dict]:
    for env_name in (
        "AISTUDIO_COOKIES_JSON",
        "COLAB_COOKIES_JSON",
    ):
        raw_env = os.environ.get(env_name, "").strip()
        if raw_env:
            return normalize_cookies_for_playwright(json.loads(raw_env))

    cookie_file = Path(cookies_path)
    if cookie_file.exists():
        raw_text = cookie_file.read_text(encoding="utf-8").strip()
        if raw_text:
            return normalize_cookies_for_playwright(json.loads(raw_text))

    raise FileNotFoundError(
        "No AI Studio cookies found. Paste raw JSON into AISTUDIO_COOKIES_JSON (or COLAB_COOKIES_JSON) in GitHub Secrets."
    )


def _check_auth_or_captcha(
    page: object,
    screenshot_path: str,
    console_errors: list[str],
    cookie_diag: dict | None = None,
) -> dict | None:
    current_url = (page.url or "").lower()
    if "accounts.google.com" in current_url:
        page.screenshot(path=screenshot_path, full_page=False)
        missing = (cookie_diag or {}).get("missingAuthCookies") or []
        missing_hint = (
            f" Missing auth cookies: {', '.join(missing[:5])}."
            if missing
            else " All core cookies were present — session expired or blocked by datacenter IP."
        )
        return {
            "ok": False,
            "authState": "signed_out",
            "url": page.url,
            "cookieDiag": cookie_diag,
            "consoleErrors": console_errors[-5:],
            "reason": (
                f"AI Studio redirected to Sign-in (accounts.google.com).{missing_hint} "
                "Paste fresh raw JSON into AISTUDIO_COOKIES_JSON."
            ),
            "screenshot": screenshot_path,
        }

    html_lower = (page.content() or "").lower()
    for signal in CAPTCHA_SIGNALS:
        if signal in html_lower:
            page.screenshot(path=screenshot_path, full_page=False)
            return {
                "ok": False,
                "authState": "verification_required",
                "url": page.url,
                "consoleErrors": console_errors[-5:],
                "reason": f"Google verification/CAPTCHA detected ({signal}) at {page.url}.",
                "screenshot": screenshot_path,
            }
    return None


def _attach_youtube_video(
    page: object,
    youtube_url: str,
    start_time: str = "",
    end_time: str = "",
    fps: float | None = None,
    actions: list[str] | None = None,
) -> None:
    log_actions = actions if actions is not None else []
    add_btn = page.locator(
        "button[aria-label*='Insert'], button[aria-label*='Add'], "
        "button:has-text('Insert'), button:has-text('add_circle')"
    ).first
    add_btn.click(timeout=10000)
    time.sleep(0.9)

    yt_option = page.locator(
        ":text-is('YouTube Video'), button:has-text('YouTube Video'), "
        "[role='menuitem']:has-text('YouTube')"
    ).first
    yt_option.click(timeout=10000)
    time.sleep(1.0)
    log_actions.append("Opened YouTube Video dialog")

    url_input = page.locator(
        "input[placeholder*='youtu'], input[aria-label*='YouTube'], "
        "mat-dialog-container input[type='text'], dialog input"
    ).first
    url_input.fill(youtube_url, timeout=10000)
    time.sleep(1.5)

    if start_time:
        start_in = page.locator("input[placeholder*='1m10s'], input[aria-label*='Start']").first
        if start_in.is_visible(timeout=1500):
            start_in.fill(start_time)

    if end_time:
        end_in = page.locator("input[placeholder*='2m30s'], input[aria-label*='End']").first
        if end_in.is_visible(timeout=1500):
            end_in.fill(end_time)

    if fps and fps > 0:
        fps_in = page.locator("input[placeholder*='FPS'], input[aria-label*='FPS']").first
        if fps_in.is_visible(timeout=1500):
            fps_in.fill(str(fps))

    save_btn = page.locator("button:has-text('Save'), button:has-text('Insert')").last
    save_btn.click(timeout=10000)
    time.sleep(2.0)
    log_actions.append("Attached YouTube URL")


def _extract_last_response(page: object) -> str:
    for sel in (
        "ms-chat-turn:last-of-type",
        "[data-turn-role='model']",
        ".model-response",
        "ms-text-chunk",
    ):
        try:
            loc = page.locator(sel)
            if loc.count() > 0:
                txt = (loc.last.inner_text(timeout=4000) or "").strip()
                if txt:
                    return txt[:3600]
        except Exception:
            pass
    return ""


def _wait_for_run_completion(page: object, wait_sec: int = 30) -> None:
    """Waits until Run button becomes enabled again or wait_sec expires."""
    deadline = time.time() + max(8, wait_sec)
    time.sleep(4)
    while time.time() < deadline:
        try:
            stop_btn = page.locator("button:has-text('Stop')").first
            if not stop_btn.is_visible(timeout=600):
                # Give final tokens 1.5s to flush into DOM
                time.sleep(1.5)
                break
        except Exception:
            break
        time.sleep(1.5)


def _open_context(p: object, cookies: list[dict], accept_downloads: bool = True):
    browser = _launch_chromium(p)
    ctx_kwargs: dict = {
        "viewport": {"width": 1366, "height": 900},
        "accept_downloads": accept_downloads,
        "user_agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "locale": "en-US",
    }
    if STORAGE_STATE_PATH.exists():
        ctx_kwargs["storage_state"] = str(STORAGE_STATE_PATH)
    context = browser.new_context(**ctx_kwargs)
    inject_stats = add_cookies_safely(context, cookies)
    cookie_diag = inspect_google_cookies(cookies)
    cookie_diag["loaded"] = inject_stats["loaded"]
    cookie_diag["rejectedCount"] = len(inject_stats["rejected"])
    page = context.new_page()
    page.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
    console_errors: list[str] = []
    page.on(
        "console",
        lambda msg: console_errors.append(msg.text[:160]) if msg.type == "error" else None,
    )
    return browser, context, page, console_errors, cookie_diag


def _run_edge_tts_fallback(text: str, out_path: Path, voice: str = "") -> tuple[bool, str]:
    chosen_voice = voice or os.environ.get("CLAWREEL_TTS_VOICE", "am-ET-MekdesNeural")
    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "edge_tts",
                "--voice",
                chosen_voice,
                "--text",
                text,
                "--write-media",
                str(out_path),
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode == 0 and out_path.exists() and out_path.stat().st_size > 1000:
            return True, f"edge-tts ({chosen_voice})"
        return False, (proc.stderr or proc.stdout or "edge-tts failed")[:250]
    except Exception as exc:
        return False, f"edge-tts exception: {exc}"


def _with_page_error_capture(
    page: object,
    browser: object,
    screenshot_path: str,
    console_errors: list[str],
    actions: list[str],
    exc: BaseException,
) -> dict:
    final_url = ""
    try:
        final_url = page.url
        page.screenshot(path=screenshot_path, full_page=False)
    except Exception:
        pass
    try:
        browser.close()
    except Exception:
        pass
    return {
        "ok": False,
        "url": final_url,
        "actions": actions,
        "consoleErrors": console_errors[-5:],
        "reason": f"{type(exc).__name__}: {str(exc)[:500]}",
        "screenshot": screenshot_path,
    }


def run_aistudio_action(
    action: str,
    prompt: str = "",
    youtube_url: str = "",
    start_time: str = "",
    end_time: str = "",
    fps: float | None = None,
    session_url: str = "",
    voice_name: str = "",
    cookies_path: str = "cookies.json",
    screenshot_path: str = DEFAULT_SHOT,
    audio_path: str = DEFAULT_AUDIO,
    image_path: str = DEFAULT_IMAGE,
    wait_sec: int = 35,
) -> dict:
    """Unified remote controller for Google AI Studio Playground features."""
    act = (action or "chat").strip().lower()
    if act in ("chat", "video", "voice", "image") and not (prompt or "").strip():
        return {"ok": False, "reason": f"Prompt/text is required for action='{act}'.", "screenshot": ""}

    try:
        cookies = _load_aistudio_cookies(cookies_path)
    except Exception as exc:
        return {"ok": False, "reason": str(exc), "screenshot": ""}

    if act == "new_chat":
        target_url = AISTUDIO_NEW_CHAT_URL
    elif act == "voice":
        target_url = AISTUDIO_SPEECH_URL
    elif act == "image":
        target_url = AISTUDIO_IMAGE_URL
    elif act in ("reload", "health", "shot"):
        target_url = session_url if session_url.startswith(AISTUDIO_BASE) else AISTUDIO_NEW_CHAT_URL
    else:
        target_url = session_url if (act == "chat" and session_url.startswith(AISTUDIO_BASE)) else AISTUDIO_NEW_CHAT_URL

    from playwright.sync_api import sync_playwright

    captured_media: list[tuple[str, bytes]] = []
    actions: list[str] = []

    with sync_playwright() as p:
        try:
            browser, _ctx, page, console_errors, cookie_diag = _open_context(p, cookies)
        except Exception as exc:
            return {"ok": False, "reason": f"Chromium launch failed: {exc}", "screenshot": ""}

        def _on_response(resp: object) -> None:
            try:
                ctype = (resp.headers.get("content-type") or "").lower()
                if act == "voice" and ("audio/" in ctype or resp.url.endswith((".wav", ".mp3"))):
                    body = resp.body()
                    if len(body) > 2000:
                        captured_media.append((ctype, body))
                elif act == "image" and ("image/png" in ctype or "image/jpeg" in ctype or "image/webp" in ctype):
                    if "googleusercontent" in resp.url or "generativelanguage" in resp.url or "blob:" in resp.url:
                        body = resp.body()
                        if len(body) > 15000:
                            captured_media.append((ctype, body))
            except Exception:
                pass

        if act in ("voice", "image"):
            page.on("response", _on_response)

        try:
            # Fast warm-up on google.com origin so rotating/session cookies settle before AI Studio
            try:
                page.goto("https://www.google.com/ncr", wait_until="domcontentloaded", timeout=20000)
                time.sleep(1.2)
                actions.append("Warmed google.com session")
            except Exception:
                pass

            page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
            time.sleep(5)
            actions.append(f"Opened {target_url}")

            if act == "reload":
                page.reload(wait_until="domcontentloaded", timeout=60000)
                time.sleep(5)
                actions.append("Reloaded page")

            blocker = _check_auth_or_captcha(page, screenshot_path, console_errors, cookie_diag)
            if blocker:
                # For voice mode, give an automatic edge-tts backup so user still gets audio!
                if act == "voice" and prompt.strip():
                    out_a = Path(audio_path)
                    ok_fb, fb_info = _run_edge_tts_fallback(prompt.strip(), out_a, voice_name)
                    if ok_fb:
                        blocker["fallbackAudioPath"] = str(out_a)
                        blocker["fallbackProvider"] = fb_info
                browser.close()
                return blocker

            try:
                _ctx.storage_state(path=str(STORAGE_STATE_PATH))
                actions.append("Saved Google session state")
            except Exception:
                pass

            if act in ("new_chat", "reload", "health", "shot"):
                page.screenshot(path=screenshot_path, full_page=False)
                final_url = page.url
                browser.close()
                return {
                    "ok": True,
                    "action": act,
                    "authState": "signed_in",
                    "url": final_url,
                    "sessionUrl": final_url if final_url.startswith(AISTUDIO_BASE) else AISTUDIO_NEW_CHAT_URL,
                    "actions": actions,
                    "consoleErrors": console_errors[-5:],
                    "reason": f"AI Studio {act} succeeded ({len(cookies)} cookies).",
                    "screenshot": screenshot_path,
                }

            if act == "video" or youtube_url.strip():
                _attach_youtube_video(
                    page,
                    youtube_url.strip(),
                    start_time=start_time,
                    end_time=end_time,
                    fps=fps,
                    actions=actions,
                )

            if act == "voice":
                box = page.locator(
                    "textarea[placeholder*='text'], textarea[placeholder*='speak'], "
                    "textarea[placeholder*='prompt'], textarea"
                ).last
                box.fill(prompt.strip(), timeout=12000)
                actions.append("Entered speech text")
                run_btn = page.locator(
                    "button:has-text('Run'), button:has-text('Generate'), button[aria-label*='Run']"
                ).last
                run_btn.click(timeout=10000)
                actions.append("Clicked Generate/Run")
                _wait_for_run_completion(page, wait_sec)

                saved_audio = ""
                provider = "aistudio-cookie"
                if captured_media:
                    out_a = Path(audio_path)
                    out_a.write_bytes(captured_media[-1][1])
                    saved_audio = str(out_a)
                    actions.append(f"Captured audio ({len(captured_media[-1][1]) // 1024} KB)")
                else:
                    # Try clicking explicit download button if audio player exists
                    try:
                        dl_btn = page.locator("button[aria-label*='Download'], a[download]").first
                        if dl_btn.is_visible(timeout=2000):
                            with page.expect_download(timeout=10000) as dl_info:
                                dl_btn.click()
                            dl_info.value.save_as(audio_path)
                            saved_audio = audio_path
                            actions.append("Downloaded audio via UI button")
                    except Exception:
                        pass

                if not saved_audio:
                    out_a = Path(audio_path)
                    ok_fb, fb_info = _run_edge_tts_fallback(prompt.strip(), out_a, voice_name)
                    if ok_fb:
                        saved_audio = str(out_a)
                        provider = fb_info
                        actions.append(f"Used voice fallback: {fb_info}")

                page.screenshot(path=screenshot_path, full_page=False)
                final_url = page.url
                browser.close()
                return {
                    "ok": bool(saved_audio),
                    "action": act,
                    "provider": provider,
                    "audioPath": saved_audio,
                    "url": final_url,
                    "sessionUrl": final_url,
                    "actions": actions,
                    "consoleErrors": console_errors[-5:],
                    "reason": (
                        f"Voice generated via {provider}"
                        if saved_audio
                        else "AI Studio did not return downloadable audio in headless mode."
                    ),
                    "screenshot": screenshot_path,
                }

            if act == "image":
                box = page.locator(
                    "textarea[placeholder*='prompt'], textarea[placeholder*='describe'], textarea"
                ).last
                box.fill(prompt.strip(), timeout=12000)
                actions.append("Entered image prompt")
                run_btn = page.locator(
                    "button:has-text('Run'), button:has-text('Generate')"
                ).last
                run_btn.click(timeout=10000)
                actions.append("Clicked Run/Generate")
                _wait_for_run_completion(page, wait_sec)

                saved_img = ""
                if captured_media:
                    out_i = Path(image_path)
                    out_i.write_bytes(captured_media[-1][1])
                    saved_img = str(out_i)
                    actions.append(f"Captured image ({len(captured_media[-1][1]) // 1024} KB)")

                page.screenshot(path=screenshot_path, full_page=False)
                final_url = page.url
                browser.close()
                return {
                    "ok": bool(saved_img),
                    "action": act,
                    "imagePath": saved_img,
                    "url": final_url,
                    "sessionUrl": final_url,
                    "actions": actions,
                    "consoleErrors": console_errors[-5:],
                    "reason": (
                        "Image generated via AI Studio cookies"
                        if saved_img
                        else "AI Studio image output could not be captured; see screenshot."
                    ),
                    "screenshot": screenshot_path,
                }

            # Standard chat or video analysis
            prompt_box = page.locator(
                "textarea[placeholder*='prompt'], textarea[aria-label*='prompt'], "
                "textarea[aria-label*='Type something'], textarea"
            ).last
            prompt_box.fill(prompt.strip(), timeout=12000)
            actions.append("Entered prompt")

            run_btn = page.locator("button:has-text('Run')").last
            run_btn.click(timeout=10000)
            actions.append("Clicked Run")
            _wait_for_run_completion(page, wait_sec)

            response_text = _extract_last_response(page)
            page.screenshot(path=screenshot_path, full_page=False)
            final_url = page.url
            browser.close()
            return {
                "ok": True,
                "action": act,
                "authState": "signed_in",
                "url": final_url,
                "sessionUrl": final_url if final_url.startswith(AISTUDIO_BASE) else AISTUDIO_NEW_CHAT_URL,
                "actions": actions,
                "responseText": response_text,
                "consoleErrors": console_errors[-5:],
                "reason": f"AI Studio {act} finished ({', '.join(actions)})",
                "screenshot": screenshot_path,
            }
        except Exception as exc:
            return _with_page_error_capture(page, browser, screenshot_path, console_errors, actions, exc)


def run_aistudio_prompt(
    prompt: str,
    youtube_url: str = "",
    start_time: str = "",
    end_time: str = "",
    fps: float | None = None,
    cookies_path: str = "cookies.json",
    screenshot_path: str = DEFAULT_SHOT,
    wait_sec: int = 35,
    session_url: str = "",
) -> dict:
    """Backwards-compatible helper for running a prompt or YouTube analysis."""
    action = "video" if youtube_url.strip() else "chat"
    return run_aistudio_action(
        action=action,
        prompt=prompt,
        youtube_url=youtube_url,
        start_time=start_time,
        end_time=end_time,
        fps=fps,
        session_url=session_url,
        cookies_path=cookies_path,
        screenshot_path=screenshot_path,
        wait_sec=wait_sec,
    )
