"""ClawReel Multi-Model Fallback Router (with strict per-model timeout)."""

from __future__ import annotations

import concurrent.futures
import json
import os
import re
import time
from typing import Callable

from google import genai

DEPRECATED_PREFIXES = ("gemini-1.5-", "gemini-2.0-")
DEPRECATED_EXACT = {"gemini-pro", "lyria-realtime-exp"}
PER_MODEL_TIMEOUT_SEC = int(os.environ.get("CLAWREEL_MODEL_TIMEOUT_SEC", "45"))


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

    def _call_single(self, client: genai.Client, model_id: str, prompt: str) -> dict:
        response = client.models.generate_content(
            model=model_id,
            contents=prompt,
            config={"response_mime_type": "application/json"},
        )
        text = (response.text or "").strip()
        if not text:
            raise RuntimeError("Empty response from model.")
        return json.loads(text)

    def run_json(
        self,
        prompt: str,
        on_fallback: Callable[[str, str, str], None] | None = None,
    ) -> tuple[str, dict]:
        if not self.models:
            raise RuntimeError(
                "No models configured. Launch GitHub Actions with model_names or send /set_models m1, m2."
            )

        client = self._get_client()
        total = len(self.models)
        errors: list[str] = []

        for offset in range(total):
            idx = (self.active_index + offset) % total
            model_id = self.models[idx]
            started = time.monotonic()
            ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            try:
                future = ex.submit(self._call_single, client, model_id, prompt)
                data = future.result(timeout=PER_MODEL_TIMEOUT_SEC)
                ex.shutdown(wait=False)
                self.active_index = idx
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
                errors.append(f"{model_id}: {err_msg}")
                if offset + 1 < total and on_fallback:
                    next_model = self.models[(idx + 1) % total]
                    on_fallback(model_id, next_model, err_msg)
            except Exception as exc:
                ex.shutdown(wait=False)
                err_msg = str(exc)[:220]
                self.stats.setdefault(model_id, {"ok": 0, "fail": 0, "last_error": ""})
                self.stats[model_id]["fail"] += 1
                self.stats[model_id]["last_error"] = err_msg
                errors.append(f"{model_id}: {err_msg}")
                if offset + 1 < total and on_fallback:
                    next_model = self.models[(idx + 1) % total]
                    on_fallback(model_id, next_model, err_msg)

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
