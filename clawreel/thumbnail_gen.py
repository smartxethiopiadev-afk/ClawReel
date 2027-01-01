"""ClawReel Separate AI Thumbnail Generator.

Uses a dedicated image-generation chain separate from the script/brain model:
1. Hugging Face Inference API (`HF_TOKEN`, default `black-forest-labs/FLUX.1-schnell`)
2. Google Gemini / Imagen API (`THUMBNAIL_API_KEY` or rotating `GEMINI_API_KEYS`)
3. Pollinations.ai (free no-key fallback for rapid testing)
"""

from __future__ import annotations

import base64
import os
import time
import urllib.parse
from pathlib import Path

import requests

from clawreel.model_router import get_gemini_api_keys


def _aspect_to_dims(aspect_ratio: str) -> tuple[int, int]:
    ratio = (aspect_ratio or "16:9").strip()
    if ratio == "9:16":
        return 768, 1344
    if ratio == "1:1":
        return 1024, 1024
    return 1280, 720


def _try_huggingface(prompt: str, aspect: str, out_path: Path) -> tuple[bool, str, str]:
    hf_token = os.environ.get("HF_TOKEN", "").strip()
    if not hf_token:
        return False, "", "HF_TOKEN not set"
    model = os.environ.get("HF_THUMBNAIL_MODEL", "black-forest-labs/FLUX.1-schnell").strip()
    w, h = _aspect_to_dims(aspect)
    url = f"https://router.huggingface.co/hf-inference/models/{model}"
    resp = requests.post(
        url,
        headers={"Authorization": f"Bearer {hf_token}", "Content-Type": "application/json"},
        json={"inputs": prompt, "parameters": {"width": w, "height": h}},
        timeout=90,
    )
    if not resp.ok:
        return False, model, f"HF HTTP {resp.status_code}: {resp.text[:220]}"
    ctype = resp.headers.get("Content-Type", "")
    if "image" not in ctype and len(resp.content) < 4000:
        return False, model, f"HF unexpected response: {resp.text[:180]}"
    out_path.write_bytes(resp.content)
    return True, model, "ok"


def _try_gemini_imagen(prompt: str, aspect: str, out_path: Path) -> tuple[bool, str, str]:
    dedicated = os.environ.get("THUMBNAIL_API_KEY", "").strip()
    keys = [dedicated] if dedicated else get_gemini_api_keys()
    if not keys:
        return False, "", "No THUMBNAIL_API_KEY or GEMINI_API_KEYS set"

    from google import genai
    from google.genai import types

    last_err = ""
    for k in keys:
        try:
            client = genai.Client(api_key=k)
            img_model = os.environ.get("GEMINI_IMAGE_MODEL", "imagen-3.0-generate-002").strip()
            resp = client.models.generate_images(
                model=img_model,
                prompt=prompt,
                config=types.GenerateImagesConfig(
                    number_of_images=1,
                    aspect_ratio=aspect if aspect in ("16:9", "9:16", "1:1") else "16:9",
                ),
            )
            generated = getattr(resp, "generated_images", None) or []
            if generated and getattr(generated[0], "image", None):
                img_bytes = generated[0].image.image_bytes
                if isinstance(img_bytes, str):
                    img_bytes = base64.b64decode(img_bytes)
                out_path.write_bytes(img_bytes)
                return True, img_model, "ok"
            last_err = "Empty image list from Imagen"
        except Exception as exc:
            last_err = str(exc)[:220]
    return False, "imagen", last_err


def _try_pollinations(prompt: str, aspect: str, out_path: Path) -> tuple[bool, str, str]:
    w, h = _aspect_to_dims(aspect)
    encoded = urllib.parse.quote(prompt[:600])
    url = f"https://image.pollinations.ai/prompt/{encoded}?width={w}&height={h}&nologo=true&seed={int(time.time()) % 99999}"
    resp = requests.get(url, timeout=60)
    if not resp.ok or len(resp.content) < 4000:
        return False, "pollinations/flux", f"HTTP {resp.status_code}"
    out_path.write_bytes(resp.content)
    return True, "pollinations/flux", "ok"


def generate_thumbnail(
    prompt: str,
    aspect_ratio: str = "16:9",
    output_path: str | None = None,
) -> dict:
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        raise ValueError("Thumbnail prompt cannot be empty.")

    out_path = Path(output_path or f"/tmp/clawreel_thumb_{int(time.time())}.png")
    enhanced_prompt = (
        f"{clean_prompt}, dramatic YouTube thumbnail composition, ultra crisp, "
        "high contrast cinematic lighting, expressive focal subject, no watermark, 8k"
    )

    errors: list[str] = []
    providers = (
        ("huggingface", _try_huggingface),
        ("gemini-imagen", _try_gemini_imagen),
        ("pollinations-free", _try_pollinations),
    )

    for provider_name, fn in providers:
        try:
            ok, model_name, detail = fn(enhanced_prompt, aspect_ratio, out_path)
            if ok and out_path.exists() and out_path.stat().st_size > 0:
                return {
                    "ok": True,
                    "provider": provider_name,
                    "model": model_name,
                    "aspectRatio": aspect_ratio,
                    "path": str(out_path),
                    "sizeKb": round(out_path.stat().st_size / 1024, 1),
                    "errorsBeforeSuccess": errors,
                }
            errors.append(f"{provider_name}: {detail}")
        except Exception as exc:
            errors.append(f"{provider_name}: {type(exc).__name__}: {str(exc)[:200]}")

    return {
        "ok": False,
        "provider": "none",
        "path": "",
        "error": "All thumbnail providers failed:\n" + "\n".join(errors),
    }
