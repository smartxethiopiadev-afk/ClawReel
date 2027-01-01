---
name: podcast-clipper
description: Analyze YouTube podcast URLs (with optional start/end timestamps & FPS) to find the most viral moments for 9:16 TikTok/Shorts clips, either via official Gemini Video API or Google AI Studio account cookies.
version: 1.0.0
user-invocable: true
metadata:
  openclaw:
    os: ["linux", "darwin"]
    requires:
      bins: ["python"]
---

# Podcast Viral Clipper Skill (OpenClaw)

Use this skill whenever the user sends a **YouTube podcast link** (`youtube.com` / `youtu.be`) or asks to find/cut viral TikTok/Shorts moments, or explicitly asks to run a prompt inside **Google AI Studio Playground via cookies**.

Always reply in friendly **Amharic** (keep timestamps, commands, URLs, and exact errors clear in English).

## Commands

### 1. Analyze YouTube Podcast via Official Gemini Video API (fast, multi-key rotating)
Supports the same video settings as AI Studio Playground (`--start`, `--end`, `--fps`).
```bash
python -u -m clawreel.cli clip --url "<YOUTUBE_URL>" --count 3 --lang Amharic
```
With optional time window & FPS:
```bash
python -u -m clawreel.cli clip --url "<YOUTUBE_URL>" --start 1m10s --end 20m00s --fps 1.0 --count 3
```

### 2. Analyze YouTube Podcast via AI Studio Account Cookies (browser Playwright)
Use when the user explicitly requests "cookie" / "AI Studio account" mode:
```bash
python -u -m clawreel.cli clip --url "<YOUTUBE_URL>" --use-cookie --start "<START>" --end "<END>"
```

### 3. Run any custom prompt inside Google AI Studio Playground (cookies)
```bash
python -u -m clawreel.cli aistudio --prompt "<PROMPT>" --youtube-url "<YOUTUBE_URL>"
```

## Rules
- Present each viral clip cleanly with timestamp range, viral score, catchy hook, caption, and the suggested `thumbnailPrompt`.
- Always send the exact error message (and mention that the screenshot was sent to Telegram) if cookie mode encounters Sign-in/CAPTCHA/selector errors.
- After presenting clips, offer to generate the thumbnail via the `thumbnail-ai` skill (`clawreel.cli thumbnail`).
