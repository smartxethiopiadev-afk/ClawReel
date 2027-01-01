"""ClawReel Smart Auto-Fix — Repairs failing Blender 4.2 bpy scripts via ModelRouter."""

from __future__ import annotations

import os
from typing import Callable

from clawreel.model_router import ModelRouter

MAX_RETRIES = int(os.environ.get("CLAWREEL_MAX_RETRIES", "3"))


def fix_blender_script(
    bpy_code: str,
    error_log: str,
    router: ModelRouter,
    on_fallback: Callable[[str, str, str], None] | None = None,
) -> tuple[str, dict]:
    prompt = f"""
You are ClawReel Smart Auto-Fix for headless Blender 4.2 Python (bpy) scripts on Google Colab T4 GPU.
Diagnose the traceback and return a fixed Blender 4.2 compatible Python script.

Important Blender 4.2 rules:
- Use `'BLENDER_EEVEE_NEXT'` or `'CYCLES'` (not `'BLENDER_EEVEE'`, and remove `scene.eevee.use_bloom` if present).
- Use Blender 4.x Principled BSDF socket names (`'Base Color'`, `'Metallic'`, `'Roughness'`, `'Emission Color'`, `'Emission Strength'`, `'Subsurface Weight'`, `'Transmission Weight'`, `'Specular IOR Level'`).
- Ensure output path `/content/render_output/scene.mp4` exists via `os.makedirs('/content/render_output', exist_ok=True)` and calls `bpy.ops.render.render(animation=True)`.

Return JSON:
{{
  "rootCause": "...",
  "changesMade": ["..."],
  "fixedCode": "...full patched python script..."
}}

SCRIPT:
```python
{bpy_code}
```

ERROR LOG:
```
{error_log}
```
"""
    return router.run_json(prompt, on_fallback=on_fallback)
