# ClawReel — Zero-Drive 3D Automation (Telegram + AI Studio Cookies + Google Colab T4 GPU)

**100% Zero-Drive** — NO `google.colab.drive.mount()`, NO OAuth popups, NO `"Please close this tab / window."`, and NO `mount failed`!

**OpenClaw-free by default (`python-fallback`)** — AI Studio Cookies act as the primary **Brain**, GitHub branch `clawreel-queue` acts as the **Zero-Drive Queue** (using built-in `GITHUB_TOKEN`), and **Google Colab T4 GPU** renders high-quality **Blender 4.2** 3D videos straight to your **Telegram**.

## 1. GitHub Actions Secrets
Under **Repo Settings → Secrets and variables → Actions**:
- `TELEGRAM_BOT_TOKEN` — From `@BotFather`
- `TELEGRAM_CHAT_ID` — Your **numeric** Telegram chat ID
- `AISTUDIO_COOKIES_JSON` — Raw JSON array from Cookie-Editor (primary Brain for Chat, 3D Video scripts, Voice, YouTube analysis)
- `COLAB_COOKIES_JSON` — *(Optional)* Raw JSON array for Colab Playwright auto-open
- `COLAB_NOTEBOOK_URL` — *(Optional)* Auto-discovered from GitHub if omitted
- `GEMINI_API_KEYS` / `GEMINI_API_KEY` — *(Optional backup)* Used automatically only if cookies fail
- `HF_TOKEN` / `THUMBNAIL_API_KEY` — *(Optional)* Separate AI thumbnails (free Pollinations.ai fallback)

*(Google Drive secrets `GOOGLE_DRIVE_FOLDER_ID` and `GOOGLE_SERVICE_ACCOUNT_JSON` are **no longer required**!)*

## 2. Launch on GitHub Actions
1. Open **Actions → ClawReel Bot (Telegram + AI Studio Cookies + Colab) → Run workflow**.
2. Keep defaults: `agent_runtime: python-fallback`, `bridge_mode: hybrid`, `quality_preset: fast-real`, `auto_restart: true`, `auto_update: true`.

## 3. Google Colab T4 GPU (Zero-Drive!)
1. Open `colab/clawreel_master_render.ipynb` on Google Colab (**Runtime → Change runtime type → T4 GPU**).
2. Add optional **Colab Secrets (🔑)** on the left sidebar: `GITHUB_REPOSITORY` (e.g. `username/repo`), `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (and `GITHUB_TOKEN` only if your repo is private).
3. Tap **Run all** once — **zero Drive popup!** It installs Blender 4.2.0 in ~55s, polls `clawreel-queue` every 5s, renders with Blender 4.2 (`OPTIX`/`CUDA` + `EEVEE Next RT` + `AgX` + `loudnorm` + `yuv420p`), and sends the `.mp4` straight to Telegram.
