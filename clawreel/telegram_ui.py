"""Shared Telegram Bot UI — Persistent mobile buttons & Menu commands (zero 409 conflicts)."""

from __future__ import annotations

import requests

MAIN_KEYBOARD: dict = {
    "keyboard": [
        [{"text": "🎬 3D Video"}, {"text": "⚡ Colab Run all"}, {"text": "📊 Status"}],
        [{"text": "💬 AI Chat"}, {"text": "🆕 AI New Chat"}, {"text": "🔄 AI Reload"}],
        [{"text": "🎙 Voice Gen"}, {"text": "🖼 Thumbnail"}, {"text": "✂️ Podcast Clip"}],
        [{"text": "📸 Screenshot"}, {"text": "🩺 Health"}, {"text": "🛑 Stop"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
    "input_field_placeholder": "ርዕስ / ጥያቄ / YouTube link ላክ ወይም Button ተጫን...",
}

BOT_MENU_COMMANDS: list[dict[str, str]] = [
    {"command": "start", "description": "ዋና ገጽ እና buttons"},
    {"command": "video", "description": "3D Video (Zero-Drive → Colab T4)"},
    {"command": "voice", "description": "Voice Generator (Cookie / edge-tts)"},
    {"command": "chat", "description": "AI Studio Cookie chat (እንደ አንጎል)"},
    {"command": "newchat", "description": "አዲስ AI Studio chat ጀምር"},
    {"command": "reload", "description": "AI Studio session reload አርግ"},
    {"command": "thumb", "description": "AI Thumbnail ፍጠር"},
    {"command": "clip", "description": "YouTube link ትንተና / Podcast clip"},
    {"command": "runall", "description": "Google Colab ላይ Run all ተጫን"},
    {"command": "run", "description": "ያለውን 3D package ወደ Colab ላክ"},
    {"command": "shot", "description": "Colab live screenshot"},
    {"command": "health", "description": "AI Studio cookie login ፍተሻ"},
    {"command": "status", "description": "የ Colab job እና uptime ሁኔታ"},
    {"command": "diag", "description": "Secrets / JSON cookies ፍተሻ"},
    {"command": "quality", "description": "turbo / fast-real / ultra-real"},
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
