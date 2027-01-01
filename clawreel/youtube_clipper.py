"""ClawReel YouTube Video Analyzer & Podcast Clipper (Official Gemini Video API).

Mirrors AI Studio Playground's YouTube Video settings directly via official API:
- Direct YouTube URL (`file_data.file_uri`)
- Optional `start_offset` / `end_offset` (e.g., `1m10s` -> `70s`)
- Optional `fps` sampling rate
- Automatic multi-key + multi-model fallback across GEMINI_API_KEYS
"""

from __future__ import annotations

import concurrent.futures
import json
import re
from typing import Callable

from google import genai
from google.genai import types

from clawreel.model_router import (
    PER_MODEL_TIMEOUT_SEC,
    ModelRouter,
    extract_json_object,
    get_gemini_api_keys,
)


def parse_offset_to_seconds(raw: str | None) -> str | None:
    """Converts '1m30s', '01:30', or '90' into Gemini Duration string like '90s'."""
    text = (raw or "").strip().lower()
    if not text:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?s", text):
        return text
    if re.fullmatch(r"\d+", text):
        return f"{int(text)}s"
    if ":" in text:
        parts = [int(p) for p in text.split(":") if p.strip().isdigit()]
        if len(parts) == 2:
            return f"{parts[0] * 60 + parts[1]}s"
        if len(parts) == 3:
            return f"{parts[0] * 3600 + parts[1] * 60 + parts[2]}s"
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", text)
    if m and any(m.groups()):
        h = int(m.group(1) or 0)
        mi = int(m.group(2) or 0)
        s = int(m.group(3) or 0)
        return f"{h * 3600 + mi * 60 + s}s"
    return None


def analyze_youtube_podcast(
    youtube_url: str,
    router: ModelRouter,
    start_time: str = "",
    end_time: str = "",
    fps: float | None = None,
    clip_count: int = 3,
    lang: str = "Amharic",
    custom_prompt: str = "",
    on_fallback: Callable[[str, str, str], None] | None = None,
) -> dict:
    url = (youtube_url or "").strip()
    if not url or ("youtube.com" not in url and "youtu.be" not in url):
        raise ValueError("Please provide a valid YouTube URL (youtube.com or youtu.be).")

    keys = get_gemini_api_keys()
    if not keys:
        raise RuntimeError("GEMINI_API_KEY / GEMINI_API_KEYS is missing.")

    gemini_models = [
        m for m in router.models
        if not m.startswith(("github/", "groq/", "openrouter/", "openai/"))
    ] or ["gemini-2.5-flash", "gemini-2.5-pro"]

    start_offset = parse_offset_to_seconds(start_time)
    end_offset = parse_offset_to_seconds(end_time)
    meta_kwargs: dict = {}
    if start_offset:
        meta_kwargs["start_offset"] = start_offset
    if end_offset:
        meta_kwargs["end_offset"] = end_offset
    if fps and fps > 0:
        meta_kwargs["fps"] = float(fps)

    video_part = types.Part(
        file_data=types.FileData(file_uri=url),
        video_metadata=types.VideoMetadata(**meta_kwargs) if meta_kwargs else None,
    )

    instruction = custom_prompt.strip() or (
        f"Watch this YouTube video carefully and pick the {clip_count} MOST VIRAL moments "
        f"for 9:16 TikTok / YouTube Shorts clips (25–60 seconds each). "
        f"Write catchy titles, hooks, and captions in {lang}. "
        "Return strict JSON with keys:\n"
        "- videoTitle (string)\n"
        "- summary (string)\n"
        "- thumbnailPrompt (vivid English prompt for a separate AI thumbnail generator)\n"
        "- clips (array of {clipNumber, startTime, endTime, durationSec, viralScore, title, hook, caption, reason})\n"
        "- ffmpegHint (short FFmpeg cut note)"
    )

    attempts = [(m, k_idx, k) for m in gemini_models for k_idx, k in enumerate(keys)]
    errors: list[str] = []

    for idx, (model_id, k_idx, api_key) in enumerate(attempts):
        label = f"{model_id} [key#{k_idx + 1}]"
        ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            def _run() -> dict:
                client = genai.Client(api_key=api_key)
                resp = client.models.generate_content(
                    model=model_id,
                    contents=types.Content(
                        parts=[video_part, types.Part(text=instruction)]
                    ),
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                    ),
                )
                return extract_json_object(resp.text or "")

            data = ex.submit(_run).result(timeout=max(60, PER_MODEL_TIMEOUT_SEC + 30))
            ex.shutdown(wait=False)
            data["sourceUrl"] = url
            data["modelUsed"] = model_id
            data["videoMetadata"] = meta_kwargs
            return data
        except Exception as exc:
            ex.shutdown(wait=False, cancel_futures=True)
            err = str(exc)[:220]
            errors.append(f"{label}: {err}")
            if idx + 1 < len(attempts) and on_fallback:
                nxt_m, nxt_k, _ = attempts[idx + 1]
                on_fallback(label, f"{nxt_m} [key#{nxt_k + 1}]", err)

    raise RuntimeError(
        "YouTube Video API analysis failed across all keys/models:\n" + "\n".join(errors)
    )
