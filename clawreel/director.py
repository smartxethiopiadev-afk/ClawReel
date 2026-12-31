"""ClawReel Director — Generates YouTube Script, Blender bpy code, and Edit Plan."""

from __future__ import annotations

import os
from typing import Callable

import requests

from clawreel.model_router import DEPRECATED_EXACT, DEPRECATED_PREFIXES, ModelRouter


def list_live_api_models() -> list[str]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing from GitHub Actions Secrets.")
    resp = requests.get(
        "https://generativelanguage.googleapis.com/v1beta/models?pageSize=100",
        headers={"x-goog-api-key": api_key},
        timeout=20,
    )
    resp.raise_for_status()
    models: list[str] = []
    for item in resp.json().get("models", []):
        model_id = item.get("name", "").removeprefix("models/")
        if model_id in DEPRECATED_EXACT or model_id.startswith(DEPRECATED_PREFIXES):
            continue
        if "generateContent" in item.get("supportedGenerationMethods", []):
            models.append(model_id)
    return sorted(models)


def generate_package(
    topic: str,
    router: ModelRouter,
    on_fallback: Callable[[str, str, str], None] | None = None,
) -> dict:
    duration_sec = int(os.environ.get("CLAWREEL_DURATION_SEC", "45"))
    aspect_ratio = os.environ.get("CLAWREEL_ASPECT_RATIO", "9:16")
    render_engine = os.environ.get("CLAWREEL_RENDER_ENGINE", "EEVEE")
    fps = int(os.environ.get("CLAWREEL_FPS", "30"))
    tts_engine = os.environ.get("CLAWREEL_TTS_ENGINE", "edge-tts")
    whisper_model = os.environ.get("CLAWREEL_WHISPER_MODEL", "small")
    narration_lang = os.environ.get("CLAWREEL_NARRATION_LANG", "Amharic")

    width, height = (1080, 1920) if aspect_ratio == "9:16" else (1920, 1080)
    total_frames = max(60, duration_sec * fps)

    prompt = f"""
You are ClawReel Director for a headless Blender 3D + faster-whisper + FFmpeg NVENC YouTube pipeline.
Create a complete JSON production package for:

Topic: {topic}
Narration Language: {narration_lang}
Duration: {duration_sec}s ({total_frames} frames @ {fps}fps)
Resolution: {width}x{height} ({aspect_ratio})
Render Engine: {render_engine}
TTS Engine: {tts_engine}
Whisper Model: {whisper_model}

Return JSON with keys:
- title (string)
- hook (string)
- estimatedRenderMinutes (number)
- scenes (array of {{sceneNumber, title, startSec, endSec, narration, visualDirection, cameraMove, captionOverlay}})
- blenderScript (self-contained headless Blender 4.x bpy Python script outputting /content/render_output/scene.mp4)
- editPlan ({{aspectRatio, resolution, fps, transitions, subtitleStyle, musicMood, ffmpegCommandHint, estimatedFileSizeMb, deliveryChannel}})
"""

    model_used, data = router.run_json(prompt, on_fallback=on_fallback)
    data["modelUsed"] = model_used
    data["topic"] = topic
    return data
