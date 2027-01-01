"""ClawReel Experimental AI Studio Cookie Bridge.

Opens https://aistudio.google.com/prompts/new_chat using exported cookies.json,
submits a prompt, extracts JSON output, and captures a screenshot for Telegram.
Intended for temporary dev/testing; production uses direct API keys.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from clawreel.colab_cookie_bridge import CAPTCHA_SIGNALS, normalize_cookies_for_playwright

AISTUDIO_URL = os.environ.get(
    "AISTUDIO_URL", "https://aistudio.google.com/prompts/new_chat"
).strip()

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def extract_json_object(raw_text: str) -> dict:
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Empty response text from AI Studio.")
    # Strip markdown code fences if present
    fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*\})\s*```", text)
    if fenced:
        return json.loads(fenced.group(1))
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        return json.loads(text[start : end + 1])
    return json.loads(text)


def _launch_context(playwright, cookies: list[dict]):
    browser = playwright.chromium.launch(
        headless=True,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
            "--disable-dev-shm-usage",
        ],
    )
    context = browser.new_context(
        viewport={"width": 1366, "height": 900},
        user_agent=USER_AGENT,
        locale="en-US",
    )
    context.add_init_script(
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
    )
    context.add_cookies(cookies)
    return browser, context


def open_aistudio_with_cookies(
    prompt: str | None = None,
    cookies_path: str = "cookies.json",
    screenshot_path: str = "/tmp/clawreel_aistudio.png",
    timeout_sec: int = 75,
) -> dict:
    cookie_file = Path(cookies_path)
    if not cookie_file.exists():
        return {
            "ok": False,
            "reason": "cookies.json not found — set COLAB_COOKIES_B64 in GitHub Secrets.",
            "screenshot": "",
        }

    raw_cookies = json.loads(cookie_file.read_text(encoding="utf-8"))
    cookies = normalize_cookies_for_playwright(raw_cookies)

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, context = _launch_context(p, cookies)
        page = context.new_page()
        try:
            page.goto(AISTUDIO_URL, wait_until="domcontentloaded", timeout=60000)
            time.sleep(6)

            # Check for Google login wall or reCAPTCHA
            cur_url = page.url.lower()
            html_lower = page.content().lower()
            if "accounts.google.com" in cur_url:
                page.screenshot(path=screenshot_path, full_page=False)
                browser.close()
                return {
                    "ok": False,
                    "captcha": True,
                    "reason": "Google Sign-in required on AI Studio (cookies expired or server IP blocked).",
                    "screenshot": screenshot_path,
                }
            for signal in CAPTCHA_SIGNALS:
                if signal in html_lower:
                    page.screenshot(path=screenshot_path, full_page=False)
                    browser.close()
                    return {
                        "ok": False,
                        "captcha": True,
                        "reason": f"Google verification detected ({signal}) on AI Studio.",
                        "screenshot": screenshot_path,
                    }

            # Dismiss any welcome/terms overlay if present
            page.keyboard.press("Escape")
            time.sleep(1)

            if not prompt:
                page.screenshot(path=screenshot_path, full_page=False)
                browser.close()
                return {
                    "ok": True,
                    "reason": f"Opened AI Studio cleanly ({len(cookies)} cookies).",
                    "screenshot": screenshot_path,
                }

            # Locate AI Studio prompt box
            prompt_locator = None
            for selector in (
                'textarea[aria-label*="prompt" i]',
                'textarea[placeholder*="Type something" i]',
                'textarea',
                '[contenteditable="true"][role="textbox"]',
                '[contenteditable="true"]',
            ):
                loc = page.locator(selector).first
                if loc.count() > 0 and loc.is_visible():
                    prompt_locator = loc
                    break

            if prompt_locator is None:
                page.screenshot(path=screenshot_path, full_page=False)
                browser.close()
                return {
                    "ok": False,
                    "reason": "Could not find AI Studio prompt input box (check screenshot).",
                    "screenshot": screenshot_path,
                }

            prompt_locator.click()
            try:
                prompt_locator.fill(prompt)
            except Exception:
                page.keyboard.insert_text(prompt)
            time.sleep(1)

            # Trigger Run (button or Ctrl+Enter)
            sent = False
            for btn_sel in (
                'button[aria-label*="Run" i]',
                'button:has-text("Run")',
                'button[type="submit"]',
            ):
                btn = page.locator(btn_sel).first
                if btn.count() > 0 and btn.is_visible() and btn.is_enabled():
                    btn.click()
                    sent = True
                    break
            if not sent:
                page.keyboard.press("Control+Enter")

            # Wait for model response to stabilize
            deadline = time.monotonic() + timeout_sec
            last_text = ""
            stable_ticks = 0
            response_text = ""

            while time.monotonic() < deadline:
                time.sleep(2.5)
                body_text = ""
                for resp_sel in (
                    ".model-prompt-container",
                    '[data-turn-role="Model"]',
                    "ms-chat-turn:last-child",
                    "main",
                ):
                    loc = page.locator(resp_sel).last
                    if loc.count() > 0:
                        try:
                            txt = loc.inner_text(timeout=2000)
                            if txt and len(txt) > 30:
                                body_text = txt
                                break
                        except Exception:
                            pass

                stop_visible = False
                for stop_sel in ('button[aria-label*="Stop" i]', 'button:has-text("Stop")'):
                    st_btn = page.locator(stop_sel).first
                    if st_btn.count() > 0 and st_btn.is_visible():
                        stop_visible = True
                        break

                if body_text and "{" in body_text and "}" in body_text:
                    if not stop_visible and body_text == last_text:
                        stable_ticks += 1
                    else:
                        stable_ticks = 0
                    last_text = body_text
                    if stable_ticks >= 2:
                        response_text = body_text
                        break

            if not response_text:
                response_text = last_text

            page.screenshot(path=screenshot_path, full_page=False)
            browser.close()

            if not response_text:
                return {
                    "ok": False,
                    "reason": "AI Studio timed out without returning JSON.",
                    "screenshot": screenshot_path,
                }

            parsed = extract_json_object(response_text)
            return {
                "ok": True,
                "data": parsed,
                "reason": "Generated via AI Studio cookie session",
                "screenshot": screenshot_path,
            }
        except Exception as exc:
            try:
                page.screenshot(path=screenshot_path, full_page=False)
            except Exception:
                pass
            browser.close()
            return {"ok": False, "reason": str(exc), "screenshot": screenshot_path}
