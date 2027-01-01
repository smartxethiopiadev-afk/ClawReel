"""ClawReel Google Colab T4 GPU Render Engine (Pure Python)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import requests

from clawreel.autofix import fix_blender_script
from clawreel.model_router import ModelRouter

WORK_DIR = Path("/content/clawreel_job")
OUTPUT_DIR = Path("/content/render_output")
DRIVE_QUEUE_DIR = Path("/content/drive/MyDrive/clawreel_jobs")
DRIVE_OUTPUT_DIR = DRIVE_QUEUE_DIR / "outputs"


def render_blender_with_autofix(scene_py: Path, router: ModelRouter, max_retries: int = 3) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    video_out = OUTPUT_DIR / "scene.mp4"
    video_out.unlink(missing_ok=True)

    use_xvfb = bool(shutil.which("xvfb-run"))
    base_cmd = ["xvfb-run", "-a"] if use_xvfb else []

    for attempt in range(1, max_retries + 1):
        print(f"[ClawReel Blender] Attempt {attempt}/{max_retries} (xvfb={use_xvfb})")
        proc = subprocess.run(
            [*base_cmd, "blender", "--background", "--python-exit-code", "1", "--python", str(scene_py)],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0 and video_out.exists() and video_out.stat().st_size > 0:
            return video_out

        err_log = (proc.stderr or "") + "\n" + (proc.stdout or "")
        if attempt < max_retries and router.models and os.environ.get("GEMINI_API_KEY"):
            model_used, fixed = fix_blender_script(
                scene_py.read_text(encoding="utf-8"), err_log[-3000:], router
            )
            print(f"[Auto-Fix via {model_used}] {fixed.get('rootCause')}")
            scene_py.write_text(fixed["fixedCode"], encoding="utf-8")
        else:
            raise RuntimeError(f"Blender failed after {attempt} attempts:\n{err_log[-1000:]}")

    return video_out


def synthesize_tts(text: str, out_mp3: Path) -> Path:
    voice = os.environ.get("CLAWREEL_TTS_VOICE", "am-ET-MekdesNeural")
    clean_text = (text or "ClawReel 3D Video").strip()
    subprocess.run(
        ["edge-tts", "--voice", voice, "--text", clean_text, "--write-media", str(out_mp3)],
        check=True,
    )
    return out_mp3


def build_whisper_subtitles(audio_path: Path, ass_out: Path) -> Path:
    from faster_whisper import WhisperModel

    try:
        model = WhisperModel("small", device="cuda", compute_type="float16")
    except Exception:
        model = WhisperModel("small", device="cpu", compute_type="int8")

    segments, _ = model.transcribe(str(audio_path), word_timestamps=True)

    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Noto Sans Ethiopic,56,&H00FFFFFF,&H0000D4FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,4,2,2,48,48,150,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    def ts(sec: float) -> str:
        h = int(sec // 3600)
        m = int((sec % 3600) // 60)
        s = sec % 60
        return f"{h}:{m:02d}:{s:05.2f}"

    lines = [header]
    for seg in segments:
        txt = seg.text.strip().replace("\n", " ")
        if txt:
            lines.append(f"Dialogue: 0,{ts(seg.start)},{ts(seg.end)},Default,,0,0,0,,{txt}")

    ass_out.write_text("\n".join(lines), encoding="utf-8")
    return ass_out


def composite_nvenc(scene_mp4: Path, voice_mp3: Path, ass_path: Path, out_mp4: Path) -> Path:
    ass_escaped = str(ass_path).replace("\\", "/").replace(":", "\\:")
    nvenc_cmd = [
        "ffmpeg", "-y",
        "-stream_loop", "-1",
        "-i", str(scene_mp4),
        "-i", str(voice_mp3),
        "-vf", f"ass={ass_escaped}",
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "h264_nvenc",
        "-preset", "p5",
        "-cq", "22",
        "-c:a", "aac",
        "-b:a", "192k",
        "-movflags", "+faststart",
        "-shortest",
        str(out_mp4),
    ]
    proc = subprocess.run(nvenc_cmd, capture_output=True, text=True)
    if proc.returncode == 0 and out_mp4.exists():
        return out_mp4

    # Fallback to CPU libx264 if NVENC driver/codec is unavailable
    cpu_cmd = [
        "ffmpeg", "-y",
        "-stream_loop", "-1",
        "-i", str(scene_mp4),
        "-i", str(voice_mp3),
        "-vf", f"ass={ass_escaped}",
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "22",
        "-c:a", "aac",
        "-b:a", "192k",
        "-movflags", "+faststart",
        "-shortest",
        str(out_mp4),
    ]
    subprocess.run(cpu_cmd, check=True)
    return out_mp4


def send_video_to_telegram(mp4_path: Path, title: str, size_mb: float) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not (token and chat_id and mp4_path.exists()):
        return False
    if size_mb > 49.0:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": (
                    f"🎬 {title}\n"
                    f"Size ({size_mb} MB) exceeds Telegram 50 MB limit.\n"
                    f"Saved on Google Drive: clawreel_jobs/outputs/{mp4_path.name}"
                ),
            },
            timeout=20,
        )
        return False
    with open(mp4_path, "rb") as vid:
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendVideo",
            data={
                "chat_id": chat_id,
                "caption": f"🎬 {title} ({size_mb} MB)",
                "supports_streaming": "true",
            },
            files={"video": vid},
            timeout=180,
        )
    return resp.ok


def process_job(job_path: Path) -> dict:
    job = json.loads(job_path.read_text(encoding="utf-8"))
    pkg = job["package"]
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    scene_py = WORK_DIR / "scene.py"
    scene_py.write_text(pkg["blenderScript"], encoding="utf-8")

    router = ModelRouter(os.environ.get("CLAWREEL_MODEL_NAMES", pkg.get("modelUsed", "")))
    scene_mp4 = render_blender_with_autofix(scene_py, router)
    narration = " ".join(s["narration"] for s in pkg.get("scenes", []))
    voice_mp3 = synthesize_tts(narration, WORK_DIR / "voice.mp3")
    ass_path = build_whisper_subtitles(voice_mp3, WORK_DIR / "subs.ass")
    final_mp4 = composite_nvenc(scene_mp4, voice_mp3, ass_path, OUTPUT_DIR / f"{job['job_id']}_final.mp4")

    size_mb = round(final_mp4.stat().st_size / (1024 * 1024), 2)

    # Permanently save finished video to Google Drive (`clawreel_jobs/outputs/`)
    DRIVE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    drive_video = DRIVE_OUTPUT_DIR / final_mp4.name
    shutil.copy2(final_mp4, drive_video)

    tg_sent = send_video_to_telegram(final_mp4, pkg.get("title", job["job_id"]), size_mb)

    result = {
        "job_id": job["job_id"],
        "status": "completed",
        "size_mb": size_mb,
        "final_path": str(final_mp4),
        "drive_path": str(drive_video),
        "sent_to_telegram": tg_sent,
    }
    (DRIVE_QUEUE_DIR / f"{job['job_id']}_status.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return result
