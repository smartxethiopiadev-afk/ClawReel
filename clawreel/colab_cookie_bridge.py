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


REQUIRED_GOOGLE_COOKIES = (
    "SID",
    "HSID",
    "SSID",
    "APISID",
    "SAPISID",
    "__Secure-1PSID",
    "__Secure-3PSID",
    "__Secure-1PSIDTS",
)


def inspect_google_cookies(cookies: list[dict]) -> dict:
    """Checks cookie names only (never values!) for critical Google Sign-in cookies."""
    names = {str(c.get("name", "")) for c in cookies}
    domains = sorted({str(c.get("domain") or c.get("url") or "") for c in cookies if c.get("domain") or c.get("url")})
    missing = [req for req in REQUIRED_GOOGLE_COOKIES if req not in names]
    return {
        "total": len(cookies),
        "domains": domains[:6],
        "missingAuthCookies": missing,
        "hasCoreSession": ("SID" in names or "__Secure-1PSID" in names),
    }


def add_cookies_safely(context: object, cookies: list[dict]) -> dict:
    """Adds cookies individually so one malformed cookie never drops Google auth cookies."""
    loaded = 0
    rejected: list[str] = []
    for cookie in cookies:
        try:
            context.add_cookies([cookie])
            loaded += 1
        except Exception as exc:
            rejected.append(f"{cookie.get('name', '?')} ({str(exc)[:60]})")
    return {"loaded": loaded, "rejected": rejected}


def normalize_cookies_for_playwright(raw_data: object) -> list[dict]:
    """Converts Firefox/Chrome Cookie-Editor JSON exports into strict Playwright cookies,
    handling Google's __Host-* and __Secure-* cookie rules cleanly."""
    if isinstance(raw_data, dict) and isinstance(raw_data.get("cookies"), list):
        items = raw_data["cookies"]
    elif isinstance(raw_data, list):
        items = raw_data
    else:
        raise ValueError("cookies JSON must be a JSON array (from Cookie-Editor Export -> JSON).")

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
        # Chromium/Playwright requires Secure=True whenever SameSite=None or __Secure-/__Host-
        if same_site == "None" or name.startswith(("__Secure-", "__Host-")):
            secure = True

        cookie: dict = {
            "name": name,
            "value": value,
            "httpOnly": bool(item.get("httpOnly", False)),
            "secure": secure,
            "sameSite": same_site,
        }

        if name.startswith("__Host-"):
            # __Host-* cookies MUST use url (no domain attr), path="/", secure=True
            host = domain.lstrip(".") if domain else url
            if host and not host.startswith("http"):
                host = f"https://{host}"
            cookie["url"] = host
        elif url and not domain:
            cookie["url"] = url
            cookie["path"] = str(item.get("path") or "/")
        else:
            cookie["domain"] = domain.lstrip(".") if item.get("hostOnly") else domain
            cookie["path"] = str(item.get("path") or "/")

        exp = item.get("expires", item.get("expirationDate"))
        if isinstance(exp, (int, float)) and not item.get("session", False):
            if math.isfinite(exp) and exp > 0:
                cookie["expires"] = int(exp)

        cleaned.append(cookie)

    if not cleaned:
        raise ValueError("No valid cookies found inside cookies JSON.")
    return cleaned


def _load_raw_cookies(cookies_path: str = "cookies.json") -> object:
    cookie_file = Path(cookies_path)
    if cookie_file.exists():
        raw_text = cookie_file.read_text(encoding="utf-8").strip()
        if raw_text:
            return json.loads(raw_text)

    for env_name in ("COLAB_COOKIES_JSON", "AISTUDIO_COOKIES_JSON"):
        raw_env = os.environ.get(env_name, "").strip()
        if not raw_env:
            continue
        return json.loads(raw_env)

    raise FileNotFoundError(
        "cookies.json not found — paste raw JSON into COLAB_COOKIES_JSON or AISTUDIO_COOKIES_JSON in GitHub Secrets."
    )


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


STORAGE_STATE_PATH = Path("/tmp/clawreel_google_state.json")


def resolve_colab_notebook_url(notebook_url: str | None = None) -> tuple[str, str]:
    """Resolves Colab notebook URL via: (1) explicit/secret -> (2) GitHub Colab (Zero-Drive) -> (3) Drive API."""
    explicit = (notebook_url or os.environ.get("COLAB_NOTEBOOK_URL", "")).strip()
    if explicit:
        return explicit, "secret"

    queue_mode = os.environ.get("CLAWREEL_QUEUE_MODE", "github").strip().lower()
    repo_slug = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if queue_mode != "drive" and repo_slug:
        branch = os.environ.get("CLAWREEL_GIT_BRANCH", "main").strip() or "main"
        nb_name = os.environ.get("CLAWREEL_NOTEBOOK_NAME", "clawreel_master_render.ipynb").strip()
        return (
            f"https://colab.research.google.com/github/{repo_slug}/blob/{branch}/colab/{nb_name}",
            "github-auto",
        )

    try:
        from clawreel.drive_queue import DriveQueue

        found = DriveQueue().find_notebook_url()
        if found:
            return found, "drive-auto"
    except Exception:
        pass

    if repo_slug:
        branch = os.environ.get("CLAWREEL_GIT_BRANCH", "main").strip() or "main"
        nb_name = os.environ.get("CLAWREEL_NOTEBOOK_NAME", "clawreel_master_render.ipynb").strip()
        return (
            f"https://colab.research.google.com/github/{repo_slug}/blob/{branch}/colab/{nb_name}",
            "github-auto",
        )

    return "", "none"


def open_colab_with_cookies(
    notebook_url: str | None = None,
    cookies_path: str = "cookies.json",
    trigger_run_all: bool = True,
    job_id: str = "",
    screenshot_path: str = "/tmp/clawreel_colab.png",
) -> dict:
    url, url_source = resolve_colab_notebook_url(notebook_url)
    if not url:
        return {
            "ok": False,
            "reason": "COLAB_NOTEBOOK_URL could not be resolved from secret, Drive, or GitHub.",
            "screenshot": "",
        }

    try:
        raw_cookies = _load_raw_cookies(cookies_path)
    except FileNotFoundError as exc:
        return {"ok": False, "notebookUrl": url, "urlSource": url_source, "reason": str(exc), "screenshot": ""}
    except Exception as exc:
        return {"ok": False, "notebookUrl": url, "urlSource": url_source, "reason": f"Invalid cookies data: {exc}", "screenshot": ""}

    cookies = normalize_cookies_for_playwright(raw_cookies)
    cookie_diag = inspect_google_cookies(cookies)
    cookie_diag["urlSource"] = url_source

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        try:
            browser = _launch_chromium(p)
        except Exception as exc:
            return {
                "ok": False,
                "notebookUrl": url,
                "urlSource": url_source,
                "reason": str(exc),
                "cookieDiag": cookie_diag,
                "screenshot": "",
            }

        ctx_kwargs: dict = {
            "viewport": {"width": 1366, "height": 900},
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
        cookie_diag["loaded"] = inject_stats["loaded"]
        cookie_diag["rejectedCount"] = len(inject_stats["rejected"])
        page = context.new_page()
        page.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )

        console_errors: list[str] = []
        page.on(
            "console",
            lambda msg: console_errors.append(msg.text[:160]) if msg.type == "error" else None,
        )
        actions: list[str] = [f"Notebook URL ({url_source})"]
        try:
            # Fast warm-up on google.com origin so rotating/session cookies settle before Colab
            try:
                page.goto("https://www.google.com/ncr", wait_until="domcontentloaded", timeout=20000)
                time.sleep(1.5)
                actions.append("Warmed google.com session")
            except Exception:
                pass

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
                missing = cookie_diag["missingAuthCookies"]
                missing_hint = (
                    f" Missing Google auth cookies: {', '.join(missing[:5])} (export while logged in at accounts.google.com!)."
                    if missing
                    else " All core cookie names were present — Google rejected session from GitHub US IP or cookies expired."
                )
                return {
                    "ok": False,
                    "notebookUrl": url,
                    "urlSource": url_source,
                    "url": page.url,
                    "cookieDiag": cookie_diag,
                    "consoleErrors": console_errors[-5:],
                    "reason": (
                        f"Google redirected to Sign-in ({inject_stats['loaded']}/{len(cookies)} cookies accepted)."
                        f"{missing_hint} Paste fresh raw JSON into COLAB_COOKIES_JSON (or tap the button below to open Colab directly on your phone!)."
                    ),
                    "screenshot": screenshot_path,
                }

            for signal in CAPTCHA_SIGNALS:
                if signal in html_lower:
                    page.screenshot(path=screenshot_path, full_page=False)
                    browser.close()
                    return {
                        "ok": False,
                        "notebookUrl": url,
                        "urlSource": url_source,
                        "url": page.url,
                        "cookieDiag": cookie_diag,
                        "consoleErrors": console_errors[-5:],
                        "reason": f"Google verification detected ({signal}) at {page.url}",
                        "screenshot": screenshot_path,
                    }

            try:
                context.storage_state(path=str(STORAGE_STATE_PATH))
                actions.append("Saved Google session state")
            except Exception:
                pass

            if trigger_run_all:
                _trigger_colab_run_all(page, actions)
                time.sleep(3)

            page.screenshot(path=screenshot_path, full_page=False)
            browser.close()
            action_summary = f" [{', '.join(actions)}]" if actions else ""
            job_suffix = f" for {job_id}" if job_id else ""
            return {
                "ok": True,
                "notebookUrl": url,
                "urlSource": url_source,
                "url": current_url,
                "cookieDiag": cookie_diag,
                "actions": actions,
                "consoleErrors": console_errors[-5:],
                "reason": (
                    f"Opened Colab via cookie ({inject_stats['loaded']}/{len(cookies)} cookies, {url_source}) & triggered Run all{job_suffix}{action_summary}"
                    if trigger_run_all
                    else f"Captured live Colab screenshot ({inject_stats['loaded']}/{len(cookies)} cookies, {url_source})"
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
                "notebookUrl": url,
                "urlSource": url_source,
                "url": final_url,
                "cookieDiag": cookie_diag,
                "actions": actions,
                "consoleErrors": console_errors[-5:],
                "reason": f"{type(exc).__name__}: {str(exc)[:500]}",
                "screenshot": screenshot_path,
            }
