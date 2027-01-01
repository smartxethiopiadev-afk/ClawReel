---
name: clawreel-video
description: Generate 3D YouTube video packages (Script + Blender bpy + Edit Plan), enqueue jobs to Google Drive, trigger Google Colab T4 GPU rendering via Playwright cookie bridge, capture live Colab screenshots, inspect diagnostics/errors, update from GitHub, and stop the running GitHub Action.
version: 1.0.0
user-invocable: true
metadata:
  openclaw:
    os: ["linux", "darwin"]
    requires:
      bins: ["python"]
      env: ["GEMINI_API_KEY"]
---

# ClawReel Video Automation Skill (OpenClaw)

Use the `exec` tool to run the **ClawReel Python CLI** synchronously whenever the user asks to create a video, trigger rendering, check status, inspect errors, change Gemini models, update code from GitHub, or stop the GitHub Action. Each command finishes in ~10–45s and pushes live progress updates to Telegram automatically.

Always reply to the user in friendly **Amharic** (keep commands, model IDs, file paths, and exact error messages clear in English).

## Commands

### 1. Generate video package AND run Colab/Drive rendering (most common)
When the user sends a video topic or asks to generate and run a video:
```bash
python -u -m clawreel.cli run --topic "<USER_TOPIC>"
```

### 2. Generate video script + Blender bpy + edit plan only
```bash
python -u -m clawreel.cli generate --topic "<USER_TOPIC>"
```

### 3. Run the previously generated pending video package
```bash
python -u -m clawreel.cli run
```

### 4. Take a live Google Colab screenshot (sent directly to Telegram)
```bash
python -u -m clawreel.cli shot
```

### 5. Check active job status, models, and uptime
```bash
python -u -m clawreel.cli status
```

### 6. Run diagnostics (secrets SET/MISSING checklist & last error)
```bash
python -u -m clawreel.cli diag
```

### 7. Set Speed & Realism Quality Preset (`turbo`, `fast-real`, `ultra-real`)
```bash
python -u -m clawreel.cli quality
python -u -m clawreel.cli quality fast-real
```

### 8. Switch AI Source Mode (`cookie-first` dev vs `api-only` prod) or test AI Studio Cookie
```bash
python -u -m clawreel.cli ai-mode cookie-first
python -u -m clawreel.cli aistudio-shot
```

### 9. Manage Gemini model fallback queue
```bash
python -u -m clawreel.cli models
python -u -m clawreel.cli api-models
python -u -m clawreel.cli set-models "model-1, model-2, model-3"
```

### 8. Pull latest updates from GitHub without stopping the Action
```bash
python -u -m clawreel.cli update
```

### 9. Stop the running GitHub Action cleanly (disables auto-restart)
```bash
python -u -m clawreel.cli stop
```

## Formatting & Error Reporting Rules
- Format Telegram replies cleanly for mobile screens: short bold title, `━━━━━━━━━━━━━━━━━━━━` divider, neat `├`/`└` or `•` bullets, and backticks around file names/paths/commands (so `README.md` or `SKILL.md` never turn into fake hyperlinks).
- If ANY command returns a non-zero exit code or prints `ERROR:` / `driveError` / `playwright.ok: false`, **always show the exact error message to the user** plus one short Amharic step to fix it.
- Never hide errors or pretend a render started if it failed.
