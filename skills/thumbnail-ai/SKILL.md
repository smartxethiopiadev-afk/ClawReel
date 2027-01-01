---
name: thumbnail-ai
description: Generate high-contrast YouTube and TikTok/Shorts thumbnails using a dedicated separate AI provider chain (Hugging Face FLUX.1-schnell, Imagen/Gemini Image, or free Pollinations fallback) and send directly to Telegram.
version: 1.0.0
user-invocable: true
metadata:
  openclaw:
    os: ["linux", "darwin"]
    requires:
      bins: ["python"]
---

# Thumbnail AI Skill (OpenClaw)

Use this skill whenever the user asks to create a **thumbnail**, **cover image**, or **poster** for a YouTube video, 3D reel, or podcast clip. It uses a separate image-generation chain so your script/brain API quota is preserved.

Always reply in friendly **Amharic** (mention the provider/model used and exact errors if any).

## Commands

### 1. YouTube Landscape Thumbnail (16:9)
```bash
python -u -m clawreel.cli thumbnail --prompt "<VIVID_ENGLISH_VISUAL_PROMPT>" --aspect 16:9
```

### 2. TikTok / YouTube Shorts Cover (9:16)
```bash
python -u -m clawreel.cli thumbnail --prompt "<VIVID_ENGLISH_VISUAL_PROMPT>" --aspect 9:16
```

### 3. Square Social Post (1:1)
```bash
python -u -m clawreel.cli thumbnail --prompt "<VIVID_ENGLISH_VISUAL_PROMPT>" --aspect 1:1
```

## Rules
- Convert the user's Amharic/English idea into a vivid, crisp English visual prompt before running the command.
- The CLI sends the generated image straight to Telegram (`sendPhoto`). Confirm delivery and show which provider (`huggingface`, `gemini-imagen`, or `pollinations-free`) succeeded.
- If it fails, show the exact error message returned.
