# ClawReel + OpenClaw

100% **OpenClaw-powered**, Telegram-controlled 3D YouTube video automation running on **GitHub Actions** + **Google Colab T4 GPU (Playwright Cookie Bridge + Google Drive Queue)**.

**OpenClaw Gateway** owns the Telegram channel, speaks friendly Amharic, reports exact errors live, and uses the **`clawreel-video` OpenClaw Skill** (`exec` tool → `python -u -m clawreel.cli ...`) to generate scripts/Blender code and trigger Colab/Drive video rendering.

## 1. GitHub Actions Secrets
Add these under **Repo Settings → Secrets and variables → Actions**:
- `GEMINI_API_KEY` — Official Gemini API key
- `TELEGRAM_BOT_TOKEN` — From `@BotFather`
- `TELEGRAM_CHAT_ID` — Your **numeric** Telegram chat ID
- `COLAB_COOKIES_JSON` — Raw JSON array exported directly from Cookie-Editor for Google Colab
- `AISTUDIO_COOKIES_JSON` — Raw JSON array exported directly from Cookie-Editor for Google AI Studio
- `COLAB_NOTEBOOK_URL` — *(Optional)* URL of `clawreel_master_render.ipynb` on Google Colab (auto-discovered from Drive or GitHub if omitted)
- `GOOGLE_DRIVE_FOLDER_ID` — Drive folder ID for `clawreel_jobs/`
- `GOOGLE_SERVICE_ACCOUNT_JSON` — Service Account JSON with Editor access to `clawreel_jobs/`

## 2. Launch on GitHub Actions
1. Open **Actions → ClawReel OpenClaw (Telegram-Controlled) → Run workflow**.
2. Enter comma-separated Gemini model IDs in `model_names`.
3. Choose `agent_runtime: openclaw` (default) and `bridge_mode: hybrid` (recommended).
4. Keep `auto_restart: true` and `auto_update: true` so pushes hot-update without stopping.
5. OpenClaw greets you on Telegram and runs until you tell it to stop.

## 3. What You Can Tell OpenClaw on Telegram
Just talk naturally in Amharic or English:
- *"ስለ ኢትዮጵያ ታሪክ video ፍጠርና run አርግ"* → runs `clawreel.cli run --topic "..."`
- *"Colab screenshot አምጣ"* → runs `clawreel.cli shot`
- *"status / diag አሳየኝ"* → runs `clawreel.cli status` / `diag`
- *"update አርግ"* → pulls latest GitHub changes safely without stopping
- *"stop / አቁም"* → stops GitHub Action cleanly (`auto_restart` off)

*(A standalone `python-fallback` option is also included in the workflow dropdown if you ever want to test Telegram directly without OpenClaw.)*
