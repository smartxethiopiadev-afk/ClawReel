"""Shared Telegram Bot UI — Persistent mobile buttons & Menu commands (zero 409 conflicts)."""

from __future__ import annotations

import requests

MAIN_KEYBOARD: dict = {
    "keyboard": [
        [{"text": "🎬 3D Video"}, {"text": "⚡ Colab Run all"}, {"text": "📊 Status"}],
        [{"text": "🆕 AI New Chat"}, {"text": "🔄 AI Reload"}, {"text": "📸 Screenshot"}],
        [{"text": "🎙 Voice Gen"}, {"text": "🖼 Thumbnail"}, {"text": "✂️ Podcast Clip"}],
        [{"text": "🩺 Diag"}, {"text": "🔄 Update"}, {"text": "🛑 Stop"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
    "input_field_placeholder": "ርዕስ / YouTube link ላክ ወይም Button ተጫን...",
}

BOT_MENU_COMMANDS: list[dict[str, str]] = [
    {"command": "start", "description": "ዋና ገጽ እና buttons"},
    {"command": "status", "description": "የ Colab job እና uptime ሁኔታ"},
    {"command": "runall", "description": "Google Colab ላይ Run all ተጫን"},
    {"command": "shot", "description": "Colab / AI Studio screenshot"},
    {"command": "diag", "description": "Secrets / JSON cookies ፍተሻ"},
    {"command": "quality", "description": "turbo / fast-real / ultra-real"},
    {"command": "models", "description": "የ API ሞዴሎች እና key ብዛት"},
    {"command": "update", "description": "አዲስ GitHub ለውጥ አዘምን"},
    {"command": "stop", "description": "GitHub Action-ኡን አቁም"},
]


def register_telegram_menu(bot_token: str) -> tuple[bool, str]:
    token = (bot_token or "").strip()
    if not token:
        return False, "Missing TELEGRAM_BOT_TOKEN"
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/setMyCommands",
            json={"commands": BOT_MENU_COMMANDS},
            timeout=15,
        )
        if resp.ok:
            return True, "ok"
        return False, f"HTTP {resp.status_code}: {resp.text[:200]}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
