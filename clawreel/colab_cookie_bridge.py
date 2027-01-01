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


def _load_raw_cookies(cookies_path: str = "cookies.json") -> object:
    cookie_file = Path(cookies_path)
    if cookie_file.exists():
        raw_text = cookie_file.read_text(encoding="utf-8").strip()
        if raw_text:
            return json.loads(raw_text)

    b64_env = os.environ.get("COLAB_COOKIES_B64", "").strip()
    if not b64_env:
        raise FileNotFoundError(
            "cookies.json not found — configure COLAB_COOKIES_B64 in GitHub Secrets."
        )
    if b64_env.startswith("[") or b64_env.startswith("{"):
        return json.loads(b64_env)

    import base64

    compact = "".join(b64_env.split())
    pad = (-len(compact)) % 4
    decoded = base64.b64decode(compact + ("=" * pad)).decode("utf-8")
    return json.loads(decoded)


def _click_dialog_buttons(page: object, actions: list[str]) -> None:
    """Auto-confirms Colab trust/Drive modals ('Run anyway', 'Connect to Google Drive')."""
    labels = (
        ("Run anyway", "Clicked 'Run anyway'"),
        ("Connect to Google Drive", "Clicked 'Connect to Google Drive'"),
        ("Permit", "Clicked 'Permit'"),
    )
    for label, note in labels:
        try:
            btn = page.locator(
                f"md-dialog button:has-text('{label}'), "
                f"paper-dialog button:has-text('{label}'), "
                f"mwc-dialog button:has-text('{label}'), "
                f"colab-dialog button:has-text('{label}'), "
                f"button:has-text('{label}')"
            ).first
            if btn.is_visible(timeout=400):
                btn.click(timeout=2000)
                if note not in actions:
                    actions.append(note)
                time.sleep(1.5)
        except Exception:
            pass


def _trigger_colab_run_all(page: object, actions: list[str]) -> None:
    """Clicks Connect if needed, then triggers Runtime -> Run all (menu + Ctrl+F9)."""
    try:
        connect_btn = page.locator("colab-connect-button button, #connect").first
        if connect_btn.is_visible(timeout=1500):
            txt = (connect_btn.inner_text(timeout=1000) or "").strip().lower()
            if "connect" in txt and "connected" not in txt and "reconnect" not in txt:
                connect_btn.click(timeout=2500)
                actions.append("Clicked Connect")
                time.sleep(3)
    except Exception:
        pass

    clicked_menu = False
    try:
        runtime_menu = page.locator("#runtime-menu-button, [aria-label='Runtime'], colab-menu-button:has-text('Runtime')").first
        if runtime_menu.is_visible(timeout=2000):
            runtime_menu.click(timeout=2500)
            time.sleep(0.8)
            run_all_item = page.locator("[command='runall'], :text-is('Run all'), paper-item:has-text('Run all')").first
            if run_all_item.is_visible(timeout=2000):
                run_all_item.click(timeout=2500)
                clicked_menu = True
                actions.append("Clicked Runtime -> Run all")
    except Exception:
        pass

    if not clicked_menu:
        page.keyboard.press("Control+F9")
        actions.append("Pressed Control+F9 (Run all)")

    for _ in range(5):
        time.sleep(2.0)
        _click_dialog_buttons(page, actions)


def _install_chromium_if_missing() -> tuple[bool, str]:
    """Installs Playwright Chromium on-demand if the runner booted in drive-queue mode."""
    import subprocess
    import sys

    commands = (
        [sys.executable, "-m", "playwright", "install", "chromium", "--with-deps"],
        [sys.executable, "-m", "playwright", "install", "chromium"],
    )
    last_err = ""
    for cmd in commands:
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
            if proc.returncode == 0:
                return True, "installed"
            last_err = (proc.stderr or proc.stdout or "").strip()[-400:]
        except Exception as exc:
            last_err = str(exc)
    return False, last_err or "Failed to install Chromium."


def _launch_chromium(p: object) -> object:
    launch_kwargs = {
        "headless": True,
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
            "--disable-dev-shm-usage",
        ],
    }
    try:
        return p.chromium.launch(**launch_kwargs)
    except Exception as exc:
        err_lower = str(exc).lower()
        if "executable doesn't exist" in err_lower or "please run the following command" in err_lower:
            ok, detail = _install_chromium_if_missing()
            if not ok:
                raise RuntimeError(f"Chromium auto-install failed: {detail}") from exc
            return p.chromium.launch(**launch_kwargs)
        raise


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

    try:
        raw_cookies = _load_raw_cookies(cookies_path)
    except FileNotFoundError as exc:
        return {"ok": False, "reason": str(exc), "screenshot": ""}
    except Exception as exc:
        return {"ok": False, "reason": f"Invalid cookies data: {exc}", "screenshot": ""}

    cookies = normalize_cookies_for_playwright(raw_cookies)

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        try:
            browser = _launch_chromium(p)
        except Exception as exc:
            return {"ok": False, "reason": str(exc), "screenshot": ""}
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
        page.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )

        console_errors: list[str] = []
        page.on(
            "console",
            lambda msg: console_errors.append(msg.text[:160]) if msg.type == "error" else None,
        )
        actions: list[str] = []
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            try:
                page.wait_for_selector(
                    "#top-toolbar, #runtime-menu-button, colab-run-button, form[action*='signin']",
                    timeout=18000,
                )
            except Exception:
                pass
            time.sleep(3)

            current_url = (page.url or "").lower()
            html_lower = page.content().lower()
            if "accounts.google.com" in current_url:
                page.screenshot(path=screenshot_path, full_page=False)
                browser.close()
                return {
                    "ok": False,
                    "url": page.url,
                    "consoleErrors": console_errors[-5:],
                    "reason": "Google cookies expired or redirected to Sign-in (accounts.google.com). Refresh COLAB_COOKIES_B64.",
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
                        "reason": f"Google verification detected ({signal}) at {page.url}",
                        "screenshot": screenshot_path,
                    }

            if trigger_run_all:
                _trigger_colab_run_all(page, actions)
                time.sleep(3)

            page.screenshot(path=screenshot_path, full_page=False)
            browser.close()
            action_summary = f" [{', '.join(actions)}]" if actions else ""
            job_suffix = f" for {job_id}" if job_id else ""
            return {
                "ok": True,
                "url": current_url,
                "actions": actions,
                "consoleErrors": console_errors[-5:],
                "reason": (
                    f"Opened Colab via cookie ({len(cookies)} cookies) & triggered Run all{job_suffix}{action_summary}"
                    if trigger_run_all
                    else f"Captured live Colab screenshot ({len(cookies)} cookies)"
                ),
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
