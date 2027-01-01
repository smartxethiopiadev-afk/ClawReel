"""ClawReel Google Colab T4 GPU Render Engine (Fast + Photorealistic)."""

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

GPU_PRELUDE = """
import bpy
try:
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for backend in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = backend
            prefs.get_devices()
            gpus = [d for d in prefs.devices if d.type == backend]
            if gpus:
                for d in prefs.devices:
                    d.use = (d.type == backend)
                print(f"[ClawReel GPU] Enabled {backend}: {[d.name for d in gpus]}")
                break
        except Exception:
            pass
except Exception as _gpu_err:
    print("[ClawReel GPU] Prelude warning:", _gpu_err)
"""

POST_BOOST = """
import bpy as _bpy
try:
    _sc = _bpy.context.scene
    if _sc.render.engine == "CYCLES":
        _sc.cycles.device = "GPU"
        _sc.cycles.use_adaptive_sampling = True
        _sc.cycles.adaptive_threshold = 0.04
        _sc.cycles.use_denoising = True
    try:
        _sc.view_settings.view_transform = "AgX"
        _sc.view_settings.look = "AgX - Medium High Contrast"
    except Exception:
        pass
except Exception:
    pass
"""


def _inject_gpu_boost(raw_code: str) -> str:
    """Safely activates T4 OPTIX/CUDA GPU + AgX grading even if the script omitted it."""
    # Run prelude at top, and re-apply GPU+AgX right before bpy.ops.render.render(...)
    patched = GPU_PRELUDE + "\n" + raw_code
    if "bpy.ops.render.render(" in patched:
        patched = patched.replace(
            "bpy.ops.render.render(",
            POST_BOOST + "\nbpy.ops.render.render(",
            1,
        )
    return patched


def render_blender_with_autofix(scene_py: Path, router: ModelRouter, max_retries: int = 3) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    video_out = OUTPUT_DIR / "scene.mp4"
    video_out.unlink(missing_ok=True)

    use_xvfb = bool(shutil.which("xvfb-run"))
    base_cmd = ["xvfb-run", "-a"] if use_xvfb else []

    for attempt in range(1, max_retries + 1):
        boosted_py = WORK_DIR / "scene_boosted.py"
        boosted_py.write_text(
            _inject_gpu_boost(scene_py.read_text(encoding="utf-8")),
            encoding="utf-8",
        )
        print(f"[ClawReel Blender] Attempt {attempt}/{max_retries} (xvfb={use_xvfb})")
        proc = subprocess.run(
            [*base_cmd, "blender", "--background", "--python-exit-code", "1", "--python", str(boosted_py)],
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

    model_name = os.environ.get("CLAWREEL_WHISPER_MODEL", "base")
    try:
        model = WhisperModel(model_name, device="cuda", compute_type="float16")
    except Exception:
        model = WhisperModel(model_name, device="cpu", compute_type="int8")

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


def composite_nvenc(
    scene_mp4: Path,
    voice_mp3: Path,
    ass_path: Path,
    out_mp4: Path,
    target_w: int = 1080,
    target_h: int = 1920,
) -> Path:
    ass_escaped = str(ass_path).replace("\\", "/").replace(":", "\\:")
    # Fast Lanczos upscale + subtle unsharp crispness + burned Ethiopic subtitles
    vf = (
        f"scale={target_w}:{target_h}:flags=lanczos,"
        f"unsharp=5:5:0.45:5:5:0.0,"
        f"ass={ass_escaped}"
    )
    nvenc_cmd = [
        "ffmpeg", "-y",
        "-stream_loop", "-1",
        "-i", str(scene_mp4),
        "-i", str(voice_mp3),
        "-vf", vf,
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "h264_nvenc",
        "-preset", "p4",
        "-cq", "20",
        "-c:a", "aac",
        "-b:a", "192k",
        "-movflags", "+faststart",
        "-shortest",
        str(out_mp4),
    ]
    proc = subprocess.run(nvenc_cmd, capture_output=True, text=True)
    if proc.returncode == 0 and out_mp4.exists():
        return out_mp4

    cpu_cmd = [
        "ffmpeg", "-y",
        "-stream_loop", "-1",
        "-i", str(scene_mp4),
        "-i", str(voice_mp3),
        "-vf", vf,
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "20",
        "-c:a", "aac",
        "-b:a", "192k",
        "-movflags", "+faststart",
        "-shortest",
        str(out_mp4),
    ]
    subprocess.run(cpu_cmd, check=True)
    return out_mp4


def _tg_ping(text: str) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not (token and chat_id):
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text[:3900], "parse_mode": "HTML"},
            timeout=15,
        )
    except Exception:
        pass


def _write_status(job_id: str, stage: str, progress: int, detail: str = "", extra: dict | None = None) -> dict:
    payload = {
        "job_id": job_id,
        "status": stage,
        "progress_pct": progress,
        "detail": detail,
        **(extra or {}),
    }
    try:
        DRIVE_QUEUE_DIR.mkdir(parents=True, exist_ok=True)
        (DRIVE_QUEUE_DIR / f"{job_id}_status.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass
    return payload


def send_video_to_telegram(mp4_path: Path, title: str, size_mb: float) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not (token and chat_id and mp4_path.exists()):
        return False
    if size_mb > 49.0:
        _tg_ping(
            f"🎬 <b>{title}</b>\n"
            f"📦 Size ({size_mb} MB) ከ 50 MB በላይ ስለሆነ Google Drive ላይ ተቀምጧል:\n"
            f"<code>clawreel_jobs/outputs/{mp4_path.name}</code>"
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
    job_id = job["job_id"]
    pkg = job["package"]
    title = pkg.get("title", job_id)
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    scene_py = WORK_DIR / "scene.py"
    scene_py.write_text(pkg["blenderScript"], encoding="utf-8")

    aspect = pkg.get("editPlan", {}).get("aspectRatio", "9:16")
    target_w, target_h = (1080, 1920) if aspect == "9:16" else (1920, 1080)

    _write_status(job_id, "rendering_3d", 20, "Colab T4 GPU running Blender 4.2")
    _tg_ping(f"🎨 <b>Colab 1/4 · Blender 3D Render ጀምሯል</b>\n🆔 <code>{job_id}</code> · <b>{title}</b>")

    router = ModelRouter(os.environ.get("CLAWREEL_MODEL_NAMES", pkg.get("modelUsed", "")))
    scene_mp4 = render_blender_with_autofix(scene_py, router)

    _write_status(job_id, "tts_and_subtitles", 65, "Generating Amharic TTS & Whisper subtitles")
    _tg_ping(f"🎙 <b>Colab 2/4 · ድምፅ (TTS) እና Subtitles በመስራት ላይ...</b>")
    narration = " ".join(s["narration"] for s in pkg.get("scenes", []))
    voice_mp3 = synthesize_tts(narration, WORK_DIR / "voice.mp3")
    ass_path = build_whisper_subtitles(voice_mp3, WORK_DIR / "subs.ass")

    _write_status(job_id, "encoding_nvenc", 85, "FFmpeg NVENC final compositing")
    final_mp4 = composite_nvenc(
        scene_mp4,
        voice_mp3,
        ass_path,
        OUTPUT_DIR / f"{job_id}_final.mp4",
        target_w=target_w,
        target_h=target_h,
    )

    size_mb = round(final_mp4.stat().st_size / (1024 * 1024), 2)

    DRIVE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    drive_video = DRIVE_OUTPUT_DIR / final_mp4.name
    shutil.copy2(final_mp4, drive_video)

    tg_sent = send_video_to_telegram(final_mp4, title, size_mb)
    if tg_sent:
        _tg_ping(f"✅ <b>3D ቪዲዮው ተጠናቆ ተልኳል!</b> ({size_mb} MB)")

    return _write_status(
        job_id,
        "completed",
        100,
        f"Saved to Drive ({size_mb} MB)",
        {
            "size_mb": size_mb,
            "quality_preset": pkg.get("qualityPreset", "fast-real"),
            "final_path": str(final_mp4),
            "drive_path": str(drive_video),
            "sent_to_telegram": tg_sent,
        },
    )
