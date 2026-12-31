# ClawReel

100% Python, Telegram-controlled 3D video automation running on **GitHub Actions** + **Google Colab T4 GPU (Cookie Bridge + Drive Queue Backup)**.
All local UI/UX web guide files are excluded via `.gitignore` so only pure Python ClawReel files are pushed to GitHub.

## 1. GitHub Actions Secrets
Add these under **Repo Settings → Secrets and variables → Actions**:
- `GEMINI_API_KEY` — Official Gemini API key
- `TELEGRAM_BOT_TOKEN` — From `@BotFather`
- `TELEGRAM_CHAT_ID` — Your numeric Telegram chat ID (restricts bot access to you only)
- `COLAB_COOKIES_B64` — Base64 string of your exported Colab `cookies.json` (`base64 -w0 cookies.json`)
- `COLAB_NOTEBOOK_URL` — URL of `clawreel_master_render.ipynb` on Google Colab
- `GOOGLE_DRIVE_FOLDER_ID` — Drive folder ID for `clawreel_jobs/`
- `GOOGLE_SERVICE_ACCOUNT_JSON` — Service Account JSON with Drive folder access

## 2. Launch on GitHub Actions
1. Open **Actions → ClawReel Bot (Telegram-Controlled) → Run workflow**.
2. Enter **multiple comma-separated model names** in `model_names`.
3. ClawReel rotates automatically to the next model whenever one fails.
4. Keep `auto_restart: true` to stay alive across GitHub's 6-hour limit.
5. **The Action stops ONLY when you send `/stop` on Telegram.**

## 3. Telegram Commands
- `/start` — Status & command menu
- `/models` — View active model & fallback queue health
- `/api_models` — List live Gemini API models
- `/set_models m1, m2, m3` — Update fallback queue live
- `<any topic>` — Generate Script + Blender `bpy` + Edit Plan
- `/run` — Enqueue job + open Colab via Playwright cookie
- `/shot` — Capture live Google Colab screenshot
- `/status` — Job state & uptime
- `/stop` — Stop the GitHub Action immediately & disable auto-restart
