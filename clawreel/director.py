"""ClawReel Director — Generates Photorealistic, Fast Blender 4.2 bpy + Script + Edit Plan."""

from __future__ import annotations

import os
from typing import Callable

import requests

from clawreel.model_router import (
    DEPRECATED_EXACT,
    DEPRECATED_PREFIXES,
    ModelRouter,
    get_gemini_api_keys,
)

QUALITY_PRESETS = {
    "turbo": {
        "engine_pref": "BLENDER_EEVEE_NEXT",
        "width": 720,
        "height": 1280,
        "fps": 24,
        "duration_sec": 30,
        "samples": 12,
        "raytracing": False,
        "desc": "Turbo (~45s render, 720p→1080p NVENC upscale, EEVEE Next)",
    },
    "fast-real": {
        "engine_pref": "BLENDER_EEVEE_NEXT",
        "width": 1080,
        "height": 1920,
        "fps": 24,
        "duration_sec": 35,
        "samples": 24,
        "raytracing": True,
        "desc": "Fast-Real (~1.5–2.5m, 1080p AgX + EEVEE Next Raytracing)",
    },
    "ultra-real": {
        "engine_pref": "CYCLES",
        "width": 1080,
        "height": 1920,
        "fps": 24,
        "duration_sec": 30,
        "samples": 32,
        "raytracing": True,
        "desc": "Ultra-Real (~3–6m, 1080p Cycles T4 OptiX/CUDA + AgX + Nishita Sky)",
    },
}


def resolve_quality_settings(preset_override: str | None = None) -> tuple[str, dict]:
    preset_name = (
        preset_override or os.environ.get("CLAWREEL_QUALITY_PRESET", "fast-real")
    ).strip().lower()
    if preset_name not in QUALITY_PRESETS:
        preset_name = "fast-real"
    cfg = dict(QUALITY_PRESETS[preset_name])

    aspect_ratio = os.environ.get("CLAWREEL_ASPECT_RATIO", "9:16")
    if aspect_ratio != "9:16":
        cfg["width"], cfg["height"] = cfg["height"], cfg["width"]
    cfg["aspect_ratio"] = aspect_ratio

    # Respect explicit env overrides when customized
    if os.environ.get("CLAWREEL_FPS"):
        cfg["fps"] = int(os.environ["CLAWREEL_FPS"])
    if os.environ.get("CLAWREEL_DURATION_SEC"):
        cfg["duration_sec"] = int(os.environ["CLAWREEL_DURATION_SEC"])
    return preset_name, cfg


def list_live_api_models() -> list[str]:
    keys = get_gemini_api_keys()
    if not keys:
        raise RuntimeError("GEMINI_API_KEY / GEMINI_API_KEYS is missing from GitHub Actions Secrets.")
    api_key = keys[0]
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


def build_production_prompt(
    topic: str,
    quality_preset: str | None = None,
) -> tuple[str, dict, str]:
    preset_name, cfg = resolve_quality_settings(quality_preset)
    tts_engine = os.environ.get("CLAWREEL_TTS_ENGINE", "edge-tts")
    whisper_model = os.environ.get("CLAWREEL_WHISPER_MODEL", "base")
    narration_lang = os.environ.get("CLAWREEL_NARRATION_LANG", "Amharic")

    width = cfg["width"]
    height = cfg["height"]
    fps = cfg["fps"]
    duration_sec = cfg["duration_sec"]
    aspect_ratio = cfg["aspect_ratio"]
    engine_pref = cfg["engine_pref"]
    samples = cfg["samples"]
    total_frames = max(60, duration_sec * fps)

    prompt = f"""
You are ClawReel Director for a high-speed, photorealistic headless Blender 4.2 + edge-tts + faster-whisper + FFmpeg NVENC pipeline on Google Colab T4 GPU.
Create a complete JSON production package for:

Topic: {topic}
Quality Preset: {preset_name} ({cfg['desc']})
Narration Language: {narration_lang} (engaging, natural, punchy storytelling in {narration_lang})
Duration: {duration_sec}s ({total_frames} frames @ {fps}fps)
Resolution: {width}x{height} ({aspect_ratio})
Target Engine: {engine_pref}
TTS Engine: {tts_engine}
Whisper Model: {whisper_model}

STRICT BLENDER 4.2 REALISM + SPEED RULES (CRITICAL):
1. Reset scene cleanly: `bpy.ops.wm.read_factory_settings(use_empty=True)`.
2. Render dimensions & FPS: `resolution_x = {width}`, `resolution_y = {height}`, `fps = {fps}`, `frame_start = 1`, `frame_end = {total_frames}`.
3. FAST + REAL ENGINE SETUP:
   - If target is `'BLENDER_EEVEE_NEXT'`: set `scene.render.engine = 'BLENDER_EEVEE_NEXT'`, `scene.eevee.taa_render_samples = {samples}`, enable raytracing if attribute exists (`if hasattr(scene.eevee, 'use_raytracing'): scene.eevee.use_raytracing = {cfg['raytracing']}`), and NEVER use removed 3.x `scene.eevee.use_bloom`.
   - If target is `'CYCLES'` (or fallback): set `scene.render.engine = 'CYCLES'`, `scene.cycles.device = 'GPU'`, `scene.cycles.samples = {samples}`, `scene.cycles.use_adaptive_sampling = True`, `scene.cycles.adaptive_threshold = 0.04`, `scene.cycles.use_denoising = True`, `scene.cycles.max_bounces = 4`.
4. AGX CINEMA COLOR GRADING (HUGE REALISM BOOST):
   - Set `scene.view_settings.view_transform = 'AgX'` (wrapped in try/except fallback `'Filmic'`), `scene.view_settings.look = 'AgX - Medium High Contrast'` (if supported), `scene.view_settings.exposure = 0.1`.
   - Add Compositor node tree (`scene.use_nodes = True`) with subtle `CompositorNodeGlare` (`glare_type = 'FOG_GLOW'`, `threshold = 1.2`, `mix = -0.6`) between `Render Layers` and `Composite`.
5. PHOTOREALISTIC PROCEDURAL PBR & PHYSICAL SKY (NO FLAT PLASTIC):
   - Build a **Nishita Physical Sky** in the World shader (`ShaderNodeTexSky` with `sky_type = 'NISHITA'`, realistic `sun_elevation`, `air_density`, `dust_density` — or atmospheric night/neon gradient if the topic is at night).
   - Every material MUST wire procedural surface detail using `ShaderNodeTexNoise` -> `ShaderNodeBump` (to `Normal`) + `ShaderNodeValToRGB` (to `Roughness` & `Base Color`) so asphalt, skin, metal, bark, concrete, or grass look tactile and realistic!
   - Use ONLY Blender 4.2 Principled BSDF socket names (`'Base Color'`, `'Metallic'`, `'Roughness'`, `'Emission Color'`, `'Emission Strength'`, `'Coat Weight'`, `'Specular IOR Level'`).
   - Build multi-part detailed geometry (beveled edges, subdivision, spoked wheels/joints, streetlights, trees, terrain/cityscape, vehicles/props) with smooth shading (`shade_smooth()`).
   - 3-point + rim lighting, shallow Depth of Field (`camera.data.dof.use_dof = True`, `aperture_fstop = 2.8`), `TRACK_TO` constraint on the main hero object, and continuous smooth Bezier animation across `{total_frames}` frames.
6. OUTPUT SETTINGS:
   - `os.makedirs('/content/render_output', exist_ok=True)`
   - `scene.render.image_settings.file_format = 'FFMPEG'`, `scene.render.ffmpeg.format = 'MPEG4'`, `scene.render.ffmpeg.codec = 'H264'`, `scene.render.ffmpeg.constant_rate_factor = 'HIGH'`, `scene.render.filepath = '/content/render_output/scene.mp4'`
   - Call `bpy.ops.render.render(animation=True)` at the end.

Return JSON with keys:
- title (string)
- hook (string)
- estimatedRenderMinutes (number)
- scenes (array of {{sceneNumber, title, startSec, endSec, narration, visualDirection, cameraMove, captionOverlay}})
- blenderScript (complete self-contained headless Blender 4.2 bpy Python script)
- editPlan ({{aspectRatio, resolution, fps, transitions, subtitleStyle, musicMood, ffmpegCommandHint, estimatedFileSizeMb, deliveryChannel}})
"""
    return preset_name, cfg, prompt


def generate_package(
    topic: str,
    router: ModelRouter,
    on_fallback: Callable[[str, str, str], None] | None = None,
    quality_preset: str | None = None,
) -> dict:
    preset_name, _cfg, prompt = build_production_prompt(topic, quality_preset)
    model_used, data = router.run_json(prompt, on_fallback=on_fallback)
    data["modelUsed"] = model_used
    data["topic"] = topic
    data["qualityPreset"] = preset_name
    return data


def generate_package_via_aistudio(
    topic: str,
    router: ModelRouter,
    quality_preset: str | None = None,
    on_fallback: Callable[[str, str, str], None] | None = None,
) -> tuple[dict, dict]:
    """Two-stage flow: API Brain expands/polishes prompt -> AI Studio Cookies generate the 3D JSON package."""
    from clawreel.aistudio_bridge import run_aistudio_action
    from clawreel.model_router import extract_json_object

    preset_name, _cfg, base_prompt = build_production_prompt(topic, quality_preset)
    crafted_prompt = base_prompt

    # Stage 1: API Brain enhances visual direction & pacing for the topic (best-effort)
    try:
        brain_model, brain_out = router.run_json(
            f"Expand this 3D short video topic into concise, vivid English visual scene beats & camera moves "
            f"for photorealistic Blender 4.2 animation. Topic: {topic}. "
            'Return JSON with keys: {"visualBrief": "...", "heroObjects": ["..."], "lightingMood": "..."}',
            on_fallback=on_fallback,
        )
        visual_brief = str(brain_out.get("visualBrief") or "").strip()
        if visual_brief:
            crafted_prompt += (
                f"\nCREATIVE BRIEF (prepared by API brain {brain_model}):\n"
                f"- Visual direction: {visual_brief}\n"
                f"- Hero objects: {', '.join(str(x) for x in brain_out.get('heroObjects', []))}\n"
                f"- Lighting mood: {brain_out.get('lightingMood', 'cinematic')}\n"
            )
    except Exception:
        pass

    # Stage 2: Execute crafted prompt inside Google AI Studio via account cookies
    ais_res = run_aistudio_action(
        action="chat",
        prompt=crafted_prompt,
        session_url="",
        wait_sec=50,
    )
    if not ais_res.get("ok"):
        raise RuntimeError(str(ais_res.get("reason") or "AI Studio cookie execution failed"))

    raw_resp = str(ais_res.get("responseText") or "").strip()
    if not raw_resp:
        raise RuntimeError("AI Studio returned empty text response.")
    pkg = extract_json_object(raw_resp)
    pkg["modelUsed"] = "aistudio-cookie"
    pkg["topic"] = topic
    pkg["qualityPreset"] = preset_name
    return pkg, ais_res
