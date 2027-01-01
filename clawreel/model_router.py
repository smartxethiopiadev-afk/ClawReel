"""ClawReel Multi-Key & Multi-Provider Fallback Router.

Supports:
1. Multiple Google Gemini API keys (`GEMINI_API_KEYS` comma/newline-separated + `GEMINI_API_KEY`)
   rotating automatically on 429/quota/auth/timeout errors.
2. Free GitHub Models (`github/<model>` via `GITHUB_TOKEN`)
3. Groq (`groq/<model>` via `GROQ_API_KEY`)
4. OpenRouter (`openrouter/<model>` via `OPENROUTER_API_KEY`)
5. OpenAI (`openai/<model>` via `OPENAI_API_KEY`)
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

DEPRECATED_PREFIXES = ("gemini-1.5-", "gemini-2.0-")
DEPRECATED_EXACT = {"gemini-pro", "lyria-realtime-exp"}
PER_MODEL_TIMEOUT_SEC = int(os.environ.get("CLAWREEL_MODEL_TIMEOUT_SEC", "45"))


def extract_json_object(raw_text: str) -> dict:
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Empty response text from model.")
    fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*\})\s*```", text)
    if fenced:
        return json.loads(fenced.group(1))
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        return json.loads(text[start : end + 1])
    return json.loads(text)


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


def get_gemini_api_keys() -> list[str]:
    """Collects all unique Gemini API keys from GEMINI_API_KEYS and GEMINI_API_KEY."""
    combined = "\n".join(
        [
            os.environ.get("GEMINI_API_KEYS", ""),
            os.environ.get("GEMINI_API_KEY", ""),
        ]
    )
    keys: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[\n,;]+", combined):
        key = part.strip()
        if key and key not in seen:
            seen.add(key)
            keys.append(key)
    return keys


def mask_key(key: str) -> str:
    if len(key) <= 8:
        return "***"
    return f"{key[:4]}…{key[-4:]}"


class ModelRouter:
    def __init__(self, raw_models: str | None = None) -> None:
        raw = raw_models if raw_models is not None else os.environ.get("CLAWREEL_MODEL_NAMES", "")
        self.models: list[str] = parse_model_names(raw)
        self.active_index: int = 0
        self.active_key_index: int = 0
        self.stats: dict[str, dict] = {
            m: {"ok": 0, "fail": 0, "last_error": ""} for m in self.models
        }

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

    def _ordered_gemini_keys(self) -> list[tuple[int, str]]:
        keys = get_gemini_api_keys()
        if not keys:
            return []
        start = self.active_key_index % len(keys)
        ordered = [(i, keys[i]) for i in range(start, len(keys))]
        ordered.extend((i, keys[i]) for i in range(0, start))
        return ordered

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

    def _call_gemini_with_key(self, model_id: str, api_key: str, prompt: str) -> dict:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=model_id,
            contents=prompt,
            config={"response_mime_type": "application/json"},
        )
        text = (response.text or "").strip()
        if not text:
            raise RuntimeError("Empty response from model.")
        return json.loads(text)

    def _call_single(self, model_id: str, prompt: str, key_override: str | None = None) -> dict:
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

        if model_id.startswith("groq/"):
            groq_key = os.environ.get("GROQ_API_KEY", "").strip()
            if not groq_key:
                raise RuntimeError("GROQ_API_KEY secret is missing.")
            return self._call_openai_compat(
                "https://api.groq.com/openai/v1/chat/completions",
                groq_key,
                model_id.removeprefix("groq/"),
                prompt,
            )

        if model_id.startswith("openrouter/"):
            or_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
            if not or_key:
                raise RuntimeError("OPENROUTER_API_KEY secret is missing.")
            return self._call_openai_compat(
                "https://openrouter.ai/api/v1/chat/completions",
                or_key,
                model_id.removeprefix("openrouter/"),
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

        if key_override:
            return self._call_gemini_with_key(model_id, key_override, prompt)

        keys = self._ordered_gemini_keys()
        if not keys:
            raise RuntimeError("GEMINI_API_KEY / GEMINI_API_KEYS is missing from GitHub Actions Secrets.")
        return self._call_gemini_with_key(model_id, keys[0][1], prompt)

    def _effective_queue(self) -> list[str]:
        base = list(self.models)
        if base:
            start = self.active_index % len(base)
            base = base[start:] + base[:start]

        if os.environ.get("GITHUB_TOKEN") and "github/gpt-4o-mini" not in base:
            if os.environ.get("CLAWREEL_GITHUB_MODELS", "true").lower() == "true":
                base.append("github/gpt-4o-mini")
        if os.environ.get("GROQ_API_KEY") and "groq/llama-3.3-70b-versatile" not in base:
            base.append("groq/llama-3.3-70b-versatile")
        if os.environ.get("OPENROUTER_API_KEY") and "openrouter/meta-llama/llama-3.3-70b-instruct:free" not in base:
            base.append("openrouter/meta-llama/llama-3.3-70b-instruct:free")
        if os.environ.get("OPENAI_API_KEY") and "openai/gpt-4o-mini" not in base:
            base.append("openai/gpt-4o-mini")
        return base

    def _expanded_attempts(self) -> list[tuple[str, int | None, str | None]]:
        """Expands Gemini models across all configured GEMINI_API_KEYS for instant 429 rotation."""
        attempts: list[tuple[str, int | None, str | None]] = []
        ordered_keys = self._ordered_gemini_keys()
        for model_id in self._effective_queue():
            is_external = model_id.startswith(("github/", "groq/", "openrouter/", "openai/"))
            if is_external or not ordered_keys:
                attempts.append((model_id, None, None))
            else:
                for key_idx, key_val in ordered_keys:
                    attempts.append((model_id, key_idx, key_val))
        return attempts

    def run_json(
        self,
        prompt: str,
        on_fallback: Callable[[str, str, str], None] | None = None,
    ) -> tuple[str, dict]:
        attempts = self._expanded_attempts()
        if not attempts:
            raise RuntimeError(
                "No models configured. Launch GitHub Actions with model_names or send /set_models m1, m2."
            )

        total = len(attempts)
        errors: list[str] = []

        for idx, (model_id, key_idx, key_val) in enumerate(attempts):
            label = f"{model_id} [key#{key_idx + 1}]" if key_idx is not None else model_id
            started = time.monotonic()
            ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            try:
                future = ex.submit(self._call_single, model_id, prompt, key_val)
                data = future.result(timeout=PER_MODEL_TIMEOUT_SEC)
                ex.shutdown(wait=False)
                if model_id in self.models:
                    self.active_index = self.models.index(model_id)
                if key_idx is not None:
                    self.active_key_index = key_idx
                self.stats.setdefault(model_id, {"ok": 0, "fail": 0, "last_error": ""})
                self.stats[model_id]["ok"] += 1
                self.stats[model_id]["last_error"] = ""
                return model_id, data
            except concurrent.futures.TimeoutError:
                ex.shutdown(wait=False, cancel_futures=True)
                elapsed = int(time.monotonic() - started)
                err_msg = f"Timed out after {elapsed}s (limit {PER_MODEL_TIMEOUT_SEC}s)"
                self.stats.setdefault(model_id, {"ok": 0, "fail": 0, "last_error": ""})
                self.stats[model_id]["fail"] += 1
                self.stats[model_id]["last_error"] = err_msg
                errors.append(f"{label}: {err_msg}")
                if idx + 1 < total and on_fallback:
                    nxt_m, nxt_k, _ = attempts[idx + 1]
                    nxt_label = f"{nxt_m} [key#{nxt_k + 1}]" if nxt_k is not None else nxt_m
                    on_fallback(label, nxt_label, err_msg)
            except Exception as exc:
                ex.shutdown(wait=False)
                err_msg = str(exc)[:220]
                self.stats.setdefault(model_id, {"ok": 0, "fail": 0, "last_error": ""})
                self.stats[model_id]["fail"] += 1
                self.stats[model_id]["last_error"] = err_msg
                errors.append(f"{label}: {err_msg}")
                if idx + 1 < total and on_fallback:
                    nxt_m, nxt_k, _ = attempts[idx + 1]
                    nxt_label = f"{nxt_m} [key#{nxt_k + 1}]" if nxt_k is not None else nxt_m
                    on_fallback(label, nxt_label, err_msg)

        raise RuntimeError("All models/keys in fallback queue failed:\n" + "\n".join(errors))

    def status_report(self) -> str:
        keys = get_gemini_api_keys()
        header = f"Gemini API keys loaded: {len(keys)}"
        if keys:
            active_k = (self.active_key_index % len(keys)) + 1
            header += f" (active: key#{active_k} {mask_key(keys[active_k - 1])})"
        if not self.models:
            return header + "\nFallback queue is empty. Use /set_models model-1, model-2"
        lines = [header]
        for i, m in enumerate(self.models):
            marker = " (ACTIVE)" if i == (self.active_index % len(self.models)) else ""
            st = self.stats.get(m, {"ok": 0, "fail": 0, "last_error": ""})
            err = f" | last err: {st['last_error'][:60]}" if st["last_error"] else ""
            lines.append(f"{i + 1}. {m}{marker} — ok:{st['ok']} fail:{st['fail']}{err}")
        return "\n".join(lines)
