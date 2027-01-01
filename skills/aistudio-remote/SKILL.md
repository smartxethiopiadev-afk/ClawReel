---
name: aistudio-remote
description: Full remote Google AI Studio Account Manager controlled from Telegram via raw JSON cookies (`AISTUDIO_COOKIES_JSON` or `COLAB_COOKIES_JSON`). Saves mobile internet data by using API as Brain to craft prompts and AI Studio browser cookies as Hands for chat, new chat, YouTube link analysis, voice generation, image generation, reload, health check, and live screenshots with exact error reporting.
version: 1.0.0
user-invocable: true
metadata:
  openclaw:
    os: ["linux", "darwin"]
    requires:
      bins: ["python"]
---

# AI Studio Remote Account Manager Skill (OpenClaw)

Use this skill whenever the user wants **remote control of their Google AI Studio account via cookies** over Telegram (saving regular mobile data!):
- **API = Brain**: Understand the user's Amharic/English request and craft a sharp, effective prompt.
- **AI Studio Cookies = Hands**: Execute that prompt inside `aistudio.google.com` on GitHub Actions and deliver the result (text, audio, image, or live screenshot) straight back to Telegram.

Always reply in friendly **Amharic** (keep commands, URLs, and exact errors in English).

## Commands

### 1. Start a fresh AI Studio chat (`new chat` / «አዲስ chat»)
```bash
python -u -m clawreel.cli aistudio-new
```

### 2. Send a crafted prompt (continues saved chat URL!)
```bash
python -u -m clawreel.cli aistudio-chat --prompt "<CRAFTED_PROMPT>"
```
Add `--new` to start a brand-new conversation first.

### 3. Analyze any YouTube Video Link via AI Studio cookies
When the user pastes a YouTube link and asks "ምንድነው" / "ትንተና ስጠኝ" / "analyze":
```bash
python -u -m clawreel.cli aistudio-video --url "<YOUTUBE_URL>" --prompt "<CRAFTED_PROMPT>"
```
Optional time window & FPS: `--start 1m10s --end 2m30s --fps 1.0`

### 4. Voice Generator (Speech -> sends audio directly to Telegram!)
```bash
python -u -m clawreel.cli aistudio-voice --text "<TEXT_TO_SPEAK>"
```

### 5. Image Generator via AI Studio cookies (-> sends photo to Telegram!)
```bash
python -u -m clawreel.cli aistudio-image --prompt "<VIVID_ENGLISH_PROMPT>"
```

### 6. Reload / Refresh current AI Studio session
```bash
python -u -m clawreel.cli aistudio-reload
```

### 7. Health Check (verify cookies are still logged in + screenshot)
```bash
python -u -m clawreel.cli aistudio-health
```

### 8. Live Screenshot
```bash
python -u -m clawreel.cli aistudio-shot
```

## Rules
- Whenever ANY command fails (`ok: false`, Sign-in redirect, reCAPTCHA, selector miss, console error), **always show the exact error message, URL, console errors, and confirm the live screenshot was sent to Telegram** plus one short Amharic step to fix it (e.g., pasting fresh raw JSON into `AISTUDIO_COOKIES_JSON`). Never ask for Base64 or `_B64` cookies.
- If `aistudio-voice` falls back to `edge-tts`, tell the user clearly which provider generated the Telegram audio.
