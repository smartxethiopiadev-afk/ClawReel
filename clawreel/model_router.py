"""ClawReel Multi-Model & Multi-Provider Fallback Router.

Supports:
1. Google Gemini API models (with strict 45s per-model timeout)
2. Experimental `aistudio-cookie` bridge (`cookies.json` -> AI Studio Web)
3. Free GitHub Models (`github/<model>` via `GITHUB_TOKEN`) or OpenAI (`openai/<model>` via `OPENAI_API_KEY`)
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import re
import time
from typing import Callable

import requests
from google import genai

from clawreel.aistudio_cookie_bridge import extract_json_object, open_aistudio_with_cookies

DEPRECATED_PREFIXES = ("gemini-1.5-", "gemini-2.0-")
DEPRECATED_EXACT = {"gemini-pro", "lyria-realtime-exp"}
PER_MODEL_TIMEOUT_SEC = int(os.environ.get("CLAWREEL_MODEL_TIMEOUT_SEC", "45"))
VALID_AI_MODES = ("cookie-first", "api-first", "api-only")


def parse_model_names(raw: str) -> list[str]:
    parts = re.split(r"[\n,;]+", raw or "")
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in parts:
        model_id = item.strip().removeprefix("models/").strip()
        if not model_id or model_id in seen:
            continue
        if model_id in DEPRECATED_EXACT or model_id.startswith(DEPRECATED_PREFIXES):
            continue
        seen.add(model_id)
        cleaned.append(model_id)
    return cleaned


class ModelRouter:
    def __init__(self, raw_models: str | None = None) -> None:
        raw = raw_models if raw_models is not None else os.environ.get("CLAWREEL_MODEL_NAMES", "")
        self.models: list[str] = parse_model_names(raw)
        self.active_index: int = 0
        self.stats: dict[str, dict] = {
            m: {"ok": 0, "fail": 0, "last_error": ""} for m in self.models
        }
        self.last_aistudio_screenshot: str = ""

    def set_models(self, raw_models: str) -> list[str]:
        parsed = parse_model_names(raw_models)
        if not parsed:
            raise ValueError("Provide at least one valid model ID.")
        self.models = parsed
        self.active_index = 0
        self.stats = {m: {"ok": 0, "fail": 0, "last_error": ""} for m in self.models}
        return self.models

    @property
    def current_model(self) -> str:
        if not self.models:
            return ""
        return self.models[self.active_index % len(self.models)]

    def _get_client(self) -> genai.Client:
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is missing from GitHub Actions Secrets.")
        return genai.Client(api_key=api_key)

    def _call_openai_compat(self, url: str, token: str, model: str, prompt: str) -> dict:
        resp = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": "Return valid JSON only."},
                    {"role": "user", "content": prompt},
                ],
                "response_format": {"type": "json_object"},
                "temperature": 0.7,
            },
            timeout=PER_MODEL_TIMEOUT_SEC,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        return extract_json_object(content)

    def _call_single(self, model_id: str, prompt: str) -> dict:
        if model_id == "aistudio-cookie":
            res = open_aistudio_with_cookies(prompt=prompt, cookies_path="cookies.json")
            if res.get("screenshot"):
                self.last_aistudio_screenshot = str(res["screenshot"])
            if not res.get("ok"):
                raise RuntimeError(res.get("reason", "AI Studio cookie bridge failed."))
            return res["data"]

        if model_id.startswith("github/"):
            gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
            if not gh_token:
                raise RuntimeError("GITHUB_TOKEN is unavailable for GitHub Models.")
            return self._call_openai_compat(
                "https://models.inference.ai.azure.com/chat/completions",
                gh_token,
                model_id.removeprefix("github/"),
                prompt,
            )

        if model_id.startswith("openai/"):
            oai_key = os.environ.get("OPENAI_API_KEY", "").strip()
            if not oai_key:
                raise RuntimeError("OPENAI_API_KEY secret is missing.")
            return self._call_openai_compat(
                "https://api.openai.com/v1/chat/completions",
                oai_key,
                model_id.removeprefix("openai/"),
                prompt,
            )

        client = self._get_client()
        response = client.models.generate_content(
            model=model_id,
            contents=prompt,
            config={"response_mime_type": "application/json"},
        )
        text = (response.text or "").strip()
        if not text:
            raise RuntimeError("Empty response from model.")
        return json.loads(text)

    def _effective_queue(self, ai_mode: str | None = None) -> list[str]:
        mode = (ai_mode or os.environ.get("CLAWREEL_AI_MODE", "")).strip().lower()
        cookie_flag = os.environ.get("CLAWREEL_AISTUDIO_COOKIE_MODE", "false").lower() == "true"
        if not mode:
            mode = "cookie-first" if cookie_flag else "api-first"

        base = list(self.models)
        # Rotate from active_index first
        if base:
            start = self.active_index % len(base)
            base = base[start:] + base[:start]

        if mode == "cookie-first":
            base = ["aistudio-cookie"] + [m for m in base if m != "aistudio-cookie"]
        elif mode == "api-first":
            if "aistudio-cookie" not in base and cookie_flag:
                base.append("aistudio-cookie")
        elif mode == "api-only":
            base = [m for m in base if m != "aistudio-cookie"]

        # Optional free GitHub Models fallback when GITHUB_TOKEN is available
        if os.environ.get("GITHUB_TOKEN") and "github/gpt-4o-mini" not in base:
            if os.environ.get("CLAWREEL_GITHUB_MODELS", "true").lower() == "true":
                base.append("github/gpt-4o-mini")
        if os.environ.get("OPENAI_API_KEY") and "openai/gpt-4o-mini" not in base:
            base.append("openai/gpt-4o-mini")
        return base

    def run_json(
        self,
        prompt: str,
        on_fallback: Callable[[str, str, str], None] | None = None,
        ai_mode: str | None = None,
    ) -> tuple[str, dict]:
        queue = self._effective_queue(ai_mode)
        if not queue:
            raise RuntimeError(
                "No models configured. Launch GitHub Actions with model_names or send /set_models m1, m2."
            )

        total = len(queue)
        errors: list[str] = []

        for idx, model_id in enumerate(queue):
            started = time.monotonic()
            timeout = 85 if model_id == "aistudio-cookie" else PER_MODEL_TIMEOUT_SEC
            ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            try:
                future = ex.submit(self._call_single, model_id, prompt)
                data = future.result(timeout=timeout)
                ex.shutdown(wait=False)
                if model_id in self.models:
                    self.active_index = self.models.index(model_id)
                self.stats.setdefault(model_id, {"ok": 0, "fail": 0, "last_error": ""})
                self.stats[model_id]["ok"] += 1
                self.stats[model_id]["last_error"] = ""
                return model_id, data
            except concurrent.futures.TimeoutError:
                ex.shutdown(wait=False, cancel_futures=True)
                elapsed = int(time.monotonic() - started)
                err_msg = f"Timed out after {elapsed}s (limit {timeout}s)"
                self.stats.setdefault(model_id, {"ok": 0, "fail": 0, "last_error": ""})
                self.stats[model_id]["fail"] += 1
                self.stats[model_id]["last_error"] = err_msg
                errors.append(f"{model_id}: {err_msg}")
                if idx + 1 < total and on_fallback:
                    on_fallback(model_id, queue[idx + 1], err_msg)
            except Exception as exc:
                ex.shutdown(wait=False)
                err_msg = str(exc)[:220]
                self.stats.setdefault(model_id, {"ok": 0, "fail": 0, "last_error": ""})
                self.stats[model_id]["fail"] += 1
                self.stats[model_id]["last_error"] = err_msg
                errors.append(f"{model_id}: {err_msg}")
                if idx + 1 < total and on_fallback:
                    on_fallback(model_id, queue[idx + 1], err_msg)

        raise RuntimeError("All models in fallback queue failed:\n" + "\n".join(errors))

    def status_report(self) -> str:
        if not self.models:
            return "Fallback queue is empty. Use /set_models model-1, model-2"
        lines = []
        for i, m in enumerate(self.models):
            marker = " (ACTIVE)" if i == (self.active_index % len(self.models)) else ""
            st = self.stats.get(m, {"ok": 0, "fail": 0, "last_error": ""})
            err = f" | last err: {st['last_error'][:60]}" if st["last_error"] else ""
            lines.append(f"{i + 1}. {m}{marker} — ok:{st['ok']} fail:{st['fail']}{err}")
        return "\n".join(lines)
