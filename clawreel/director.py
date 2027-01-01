"""ClawReel Director — Generates Cinematic YouTube Script, Blender 4.2 bpy code, and Edit Plan."""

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
You are ClawReel Director for a headless Blender 4.2 + edge-tts + faster-whisper + FFmpeg NVENC YouTube 3D pipeline on Google Colab T4 GPU.
Create a complete JSON production package for:

Topic: {topic}
Narration Language: {narration_lang} (write engaging, natural, viral storytelling narration in {narration_lang})
Duration: {duration_sec}s ({total_frames} frames @ {fps}fps)
Resolution: {width}x{height} ({aspect_ratio})
Preferred Engine: {render_engine}
TTS Engine: {tts_engine}
Whisper Model: {whisper_model}

STRICT BLENDER 4.2 SCRIPT REQUIREMENTS (CRITICAL — DO NOT BREAK):
1. Clear default objects at start (`bpy.ops.wm.read_factory_settings(use_empty=True)`).
2. Set `scene.render.resolution_x = {width}`, `resolution_y = {height}`, `fps = {fps}`, `frame_start = 1`, `frame_end = {total_frames}`.
3. Engine selection MUST be Blender 4.2 safe:
   - Use `'BLENDER_EEVEE_NEXT'` if `'BLENDER_EEVEE_NEXT'` is valid, otherwise `'CYCLES'` (never `'BLENDER_EEVEE'` or `'use_bloom'` which changed in 4.2!).
   - If using `CYCLES`, set `scene.cycles.samples = 24`, `scene.cycles.use_denoising = True`.
4. Output directly to `/content/render_output/scene.mp4`:
   `scene.render.image_settings.file_format = 'FFMPEG'`, `scene.render.ffmpeg.format = 'MPEG4'`, `scene.render.ffmpeg.codec = 'H264'`, `scene.render.ffmpeg.constant_rate_factor = 'MEDIUM'`, `scene.render.filepath = '/content/render_output/scene.mp4'`.
5. CINEMATIC VISUAL QUALITY (NO BORING DEFAULT CUBES):
   - Build rich multi-part procedural 3D models matching the topic (e.g. articulated cyclist, spinning spoked wheels, buildings, streetlights, trees, road markings, mountains/sky) using smooth modifiers, bevels, and distinct PBR materials.
   - Use Blender 4.2 Principled BSDF socket names ONLY (`'Base Color'`, `'Metallic'`, `'Roughness'`, `'Emission Color'`, `'Emission Strength'` — NEVER old 3.x `'Subsurface'` or `'Specular'` or `'Transmission'`).
   - Add procedural World sky/sunset gradient (`ShaderNodeTexSky` or `ColorRamp` on World background) + 3-point lighting (warm Key Sun, cool Rim Area light, soft Fill) + Depth of Field on Camera (`camera.data.dof.use_dof = True`) tracking the main subject via `TRACK_TO` constraint!
   - Animate smooth camera tracking/orbiting + continuous hero motion (e.g. spinning wheels, moving character, passing scenery) across all `{total_frames}` frames with smooth Bezier interpolation.
   - End the script by calling `os.makedirs('/content/render_output', exist_ok=True)` and `bpy.ops.render.render(animation=True)`.

Return JSON with keys:
- title (string)
- hook (string)
- estimatedRenderMinutes (number)
- scenes (array of {{sceneNumber, title, startSec, endSec, narration, visualDirection, cameraMove, captionOverlay}})
- blenderScript (complete self-contained headless Blender 4.2 bpy Python script)
- editPlan ({{aspectRatio, resolution, fps, transitions, subtitleStyle, musicMood, ffmpegCommandHint, estimatedFileSizeMb, deliveryChannel}})
"""

    model_used, data = router.run_json(prompt, on_fallback=on_fallback)
    data["modelUsed"] = model_used
    data["topic"] = topic
    return data
