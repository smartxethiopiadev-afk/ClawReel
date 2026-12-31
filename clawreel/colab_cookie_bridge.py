"""ClawReel Playwright Cookie Bridge — Opens Google Colab using cookies.json."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

CAPTCHA_SIGNALS = (
    "recaptcha",
    "i'm not a robot",
    "verify it's you",
    "unusual traffic",
    "sign in to continue",
)


def open_colab_with_cookies(
    notebook_url: str | None = None,
    cookies_path: str = "cookies.json",
    trigger_run_all: bool = True,
    job_id: str = "",
    screenshot_path: str = "/tmp/clawreel_colab.png",
) -> dict:
    url = (notebook_url or os.environ.get("COLAB_NOTEBOOK_URL", "")).strip()
    if not url:
        return {"ok": False, "reason": "COLAB_NOTEBOOK_URL secret is not set.", "screenshot": ""}

    cookie_file = Path(cookies_path)
    if not cookie_file.exists():
        return {
            "ok": False,
            "reason": "cookies.json not found — configure COLAB_COOKIES_B64 in GitHub Secrets.",
            "screenshot": "",
        }

    cookies = json.loads(cookie_file.read_text(encoding="utf-8"))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        context.add_cookies(cookies)
        page = context.new_page()

        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            time.sleep(6)

            html_lower = page.content().lower()
            for signal in CAPTCHA_SIGNALS:
                if signal in html_lower:
                    page.screenshot(path=screenshot_path, full_page=False)
                    browser.close()
                    return {
                        "ok": False,
                        "reason": f"Google verification detected ({signal})",
                        "screenshot": screenshot_path,
                    }

            if trigger_run_all:
                page.keyboard.press("Control+F9")
                time.sleep(5)

            page.screenshot(path=screenshot_path, full_page=False)
            browser.close()
            return {
                "ok": True,
                "reason": (
                    f"Opened Colab via cookie & pressed Run all for {job_id}"
                    if trigger_run_all
                    else "Captured live Colab screenshot"
                ),
                "screenshot": screenshot_path,
            }
        except Exception as exc:
            try:
                page.screenshot(path=screenshot_path, full_page=False)
            except Exception:
                pass
            browser.close()
            return {"ok": False, "reason": str(exc), "screenshot": screenshot_path}
