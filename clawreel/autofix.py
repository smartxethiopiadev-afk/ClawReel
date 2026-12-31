"""ClawReel Smart Auto-Fix — Repairs failing Blender bpy scripts via ModelRouter."""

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
You are ClawReel Smart Auto-Fix for headless Blender Python (bpy) scripts on Google Colab T4 GPU.
Diagnose the traceback and return a fixed Blender 3.6/4.x compatible Python script.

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
