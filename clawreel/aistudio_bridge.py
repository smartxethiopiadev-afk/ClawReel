"""ClawReel AI Studio Account Cookie Bridge (Playwright).

Allows OpenClaw to run prompts directly inside Google AI Studio Playground
(`aistudio.google.com/prompts/new_chat`) using exported account cookies
(`AISTUDIO_COOKIES_B64` or `COLAB_COOKIES_B64` or `cookies.json`), including
attaching a YouTube URL with optional Start/End/FPS settings.

Always captures a screenshot and exact error details (URL + console errors +
exception reason) so OpenClaw can send them straight to Telegram if Google
requires verification/Sign-in or changes UI selectors.
"""

from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path

from clawreel.colab_cookie_bridge import (
    CAPTCHA_SIGNALS,
    _launch_chromium,
    normalize_cookies_for_playwright,
)

AISTUDIO_NEW_CHAT_URL = "https://aistudio.google.com/prompts/new_chat"


def _load_aistudio_cookies(cookies_path: str = "cookies.json") -> list[dict]:
    for env_name in ("AISTUDIO_COOKIES_B64", "COLAB_COOKIES_B64"):
        raw_env = os.environ.get(env_name, "").strip()
        if raw_env:
            if raw_env.startswith("[") or raw_env.startswith("{"):
                return normalize_cookies_for_playwright(json.loads(raw_env))
            compact = "".join(raw_env.split())
            pad = (-len(compact)) % 4
            decoded = base64.b64decode(compact + ("=" * pad)).decode("utf-8")
            return normalize_cookies_for_playwright(json.loads(decoded))

    cookie_file = Path(cookies_path)
    if cookie_file.exists():
        raw_text = cookie_file.read_text(encoding="utf-8").strip()
        if raw_text:
            return normalize_cookies_for_playwright(json.loads(raw_text))

    raise FileNotFoundError(
        "No AI Studio cookies found. Set AISTUDIO_COOKIES_B64 (or COLAB_COOKIES_B64) in GitHub Secrets."
    )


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
    add_btn.click(timeout=8000)
    time.sleep(0.8)

    yt_option = page.locator(
        ":text-is('YouTube Video'), button:has-text('YouTube Video'), "
        "[role='menuitem']:has-text('YouTube')"
    ).first
    yt_option.click(timeout=8000)
    time.sleep(1.0)
    log_actions.append("Opened YouTube Video dialog")

    url_input = page.locator(
        "input[placeholder*='youtu'], input[aria-label*='YouTube'], "
        "mat-dialog-container input[type='text'], dialog input"
    ).first
    url_input.fill(youtube_url, timeout=8000)
    time.sleep(1.0)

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
    save_btn.click(timeout=8000)
    time.sleep(1.5)
    log_actions.append("Attached YouTube URL")


def run_aistudio_prompt(
    prompt: str,
    youtube_url: str = "",
    start_time: str = "",
    end_time: str = "",
    fps: float | None = None,
    cookies_path: str = "cookies.json",
    screenshot_path: str = "/tmp/clawreel_aistudio.png",
    wait_sec: int = 25,
) -> dict:
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        return {"ok": False, "reason": "Prompt cannot be empty.", "screenshot": ""}

    try:
        cookies = _load_aistudio_cookies(cookies_path)
    except Exception as exc:
        return {"ok": False, "reason": str(exc), "screenshot": ""}

    from playwright.sync_api import sync_playwright

    console_errors: list[str] = []
    actions: list[str] = []

    with sync_playwright() as p:
        try:
            browser = _launch_chromium(p)
        except Exception as exc:
            return {"ok": False, "reason": f"Chromium launch failed: {exc}", "screenshot": ""}

        context = browser.new_context(
            viewport={"width": 1366, "height": 900},
            user_agent=(
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            locale="en-US",
        )
        context.add_cookies(cookies)
        page = context.new_page()
        page.on(
            "console",
            lambda msg: console_errors.append(msg.text[:160]) if msg.type == "error" else None,
        )
        page.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )

        try:
            page.goto(AISTUDIO_NEW_CHAT_URL, wait_until="domcontentloaded", timeout=60000)
            time.sleep(5)

            current_url = (page.url or "").lower()
            html_lower = page.content().lower()
            if "accounts.google.com" in current_url:
                page.screenshot(path=screenshot_path, full_page=False)
                browser.close()
                return {
                    "ok": False,
                    "url": page.url,
                    "consoleErrors": console_errors[-5:],
                    "reason": "AI Studio cookies expired or Google redirected to Sign-in (accounts.google.com). Refresh AISTUDIO_COOKIES_B64.",
                    "screenshot": screenshot_path,
                }

            for signal in CAPTCHA_SIGNALS:
                if signal in html_lower:
                    page.screenshot(path=screenshot_path, full_page=False)
                    browser.close()
                    return {
                        "ok": False,
                        "url": page.url,
                        "consoleErrors": console_errors[-5:],
                        "reason": f"Google verification/CAPTCHA detected ({signal}).",
                        "screenshot": screenshot_path,
                    }

            if youtube_url.strip():
                _attach_youtube_video(
                    page,
                    youtube_url.strip(),
                    start_time=start_time,
                    end_time=end_time,
                    fps=fps,
                    actions=actions,
                )

            prompt_box = page.locator(
                "textarea[placeholder*='prompt'], textarea[aria-label*='prompt'], "
                "textarea[aria-label*='Type something'], textarea"
            ).last
            prompt_box.fill(clean_prompt, timeout=10000)
            actions.append("Entered prompt")

            run_btn = page.locator("button:has-text('Run')").last
            run_btn.click(timeout=8000)
            actions.append("Clicked Run")
            time.sleep(max(5, wait_sec))

            response_text = ""
            try:
                turns = page.locator("ms-chat-turn, [data-turn-role='model'], .model-response")
                if turns.count() > 0:
                    response_text = (turns.last.inner_text(timeout=4000) or "").strip()
            except Exception:
                pass

            page.screenshot(path=screenshot_path, full_page=False)
            browser.close()
            return {
                "ok": True,
                "url": current_url,
                "actions": actions,
                "responseText": response_text[:3500],
                "consoleErrors": console_errors[-5:],
                "reason": f"AI Studio ran prompt via cookies ({', '.join(actions)})",
                "screenshot": screenshot_path,
            }
        except Exception as exc:
            final_url = ""
            try:
                final_url = page.url
                page.screenshot(path=screenshot_path, full_page=False)
            except Exception:
                pass
            browser.close()
            return {
                "ok": False,
                "url": final_url,
                "actions": actions,
                "consoleErrors": console_errors[-5:],
                "reason": f"{type(exc).__name__}: {str(exc)[:500]}",
                "screenshot": screenshot_path,
            }
