"""ClawReel Playwright Cookie Bridge — Opens Google Colab using cookies.json."""

from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path

CAPTCHA_SIGNALS = (
    "recaptcha",
    "i'm not a robot",
    "verify it's you",
    "unusual traffic",
    "sign in to continue",
)

VALID_SAMESITE = {
    "strict": "Strict",
    "lax": "Lax",
    "none": "None",
    "no_restriction": "None",
    "unspecified": "Lax",
    "default": "Lax",
}


def normalize_cookies_for_playwright(raw_data: object) -> list[dict]:
    """Converts Firefox/Chrome Cookie-Editor exports into strict Playwright cookies."""
    if isinstance(raw_data, dict) and isinstance(raw_data.get("cookies"), list):
        items = raw_data["cookies"]
    elif isinstance(raw_data, list):
        items = raw_data
    else:
        raise ValueError("cookies.json must be a JSON array (or object with 'cookies' list).")

    cleaned: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()
        value = str(item.get("value", ""))
        domain = str(item.get("domain", "")).strip()
        url = str(item.get("url", "")).strip()
        if not name or (not domain and not url):
            continue

        raw_ss = str(item.get("sameSite") or "").strip().lower()
        same_site = VALID_SAMESITE.get(raw_ss, "Lax")
        secure = bool(item.get("secure", False))
        # Chromium/Playwright requires Secure=True whenever SameSite=None
        if same_site == "None":
            secure = True

        cookie: dict = {
            "name": name,
            "value": value,
            "path": str(item.get("path") or "/"),
            "httpOnly": bool(item.get("httpOnly", False)),
            "secure": secure,
            "sameSite": same_site,
        }
        if url and not domain:
            cookie["url"] = url
        else:
            cookie["domain"] = domain

        exp = item.get("expires", item.get("expirationDate"))
        if isinstance(exp, (int, float)) and not item.get("session", False):
            if math.isfinite(exp) and exp > 0:
                cookie["expires"] = int(exp)

        cleaned.append(cookie)

    if not cleaned:
        raise ValueError("No valid cookies found inside cookies.json.")
    return cleaned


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

    raw_cookies = json.loads(cookie_file.read_text(encoding="utf-8"))
    cookies = normalize_cookies_for_playwright(raw_cookies)

    from playwright.sync_api import sync_playwright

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
                    f"Opened Colab via cookie ({len(cookies)} cookies) & pressed Run all for {job_id}"
                    if trigger_run_all
                    else f"Captured live Colab screenshot ({len(cookies)} cookies)"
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
