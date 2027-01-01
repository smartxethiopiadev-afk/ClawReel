"""ClawReel Google Colab T4 GPU Render Engine (Zero-Drive · High-Quality Blender 4.2)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import requests

from clawreel.autofix import fix_blender_script
from clawreel.model_router import ModelRouter, get_gemini_api_keys

WORK_DIR = Path("/content/clawreel_job")
OUTPUT_DIR = Path("/content/render_output")
LOCAL_STATUS_DIR = Path("/content/clawreel_status")
# Optional only — never required in Zero-Drive mode
OPTIONAL_DRIVE_QUEUE_DIR = Path("/content/drive/MyDrive/clawreel_jobs")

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
        _sc.cycles.adaptive_threshold = 0.03
        _sc.cycles.use_denoising = True
    elif _sc.render.engine in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        _sc.render.engine = "BLENDER_EEVEE_NEXT"
        if hasattr(_sc.eevee, "use_raytracing"):
            _sc.eevee.use_raytracing = True
        if hasattr(_sc.eevee, "use_gtao"):
            _sc.eevee.use_gtao = True
    try:
        _sc.view_settings.view_transform = "AgX"
        _sc.view_settings.look = "AgX - Medium High Contrast"
    except Exception:
        try:
            _sc.view_settings.view_transform = "Filmic"
        except Exception:
            pass
except Exception as _boost_err:
    print("[ClawReel Boost] warning:", _boost_err)
"""


def _sanitize_blender_42_code(raw_code: str) -> str:
    """Auto-upgrades common Blender 3.x API names to Blender 4.2 to prevent render crashes."""
    code = raw_code
    # Principled BSDF 4.x socket renames
    code = code.replace('["Specular"]', '["Specular IOR Level"]')
    code = code.replace("['Specular']", "['Specular IOR Level']")
    code = code.replace('["Clearcoat"]', '["Coat Weight"]')
    code = code.replace("['Clearcoat']", "['Coat Weight']")
    code = code.replace('["Clearcoat Roughness"]', '["Coat Roughness"]')
    code = code.replace("['Clearcoat Roughness']", "['Coat Roughness']")
    # Deprecated EEVEE 3.x attributes removed in 4.2
    code = re.sub(r"^(\s*).*\.use_bloom\s*=.*$", r"\1pass  # removed in Blender 4.2", code, flags=re.MULTILINE)
    code = re.sub(r"^(\s*).*\.use_ssr\s*=.*$", r"\1pass  # replaced by use_raytracing in 4.2", code, flags=re.MULTILINE)
    code = re.sub(r"^(\s*).*\.use_auto_smooth\s*=.*$", r"\1pass  # removed in Blender 4.1+", code, flags=re.MULTILINE)
    code = re.sub(r"^(\s*).*\.auto_smooth_angle\s*=.*$", r"\1pass  # removed in Blender 4.1+", code, flags=re.MULTILINE)
    code = re.sub(r"^(\s*).*\.shadow_method\s*=.*$", r"\1pass  # removed in Blender 4.2", code, flags=re.MULTILINE)
    # Use BLENDER_EEVEE_NEXT when script asks for legacy BLENDER_EEVEE
    code = code.replace("'BLENDER_EEVEE'", "'BLENDER_EEVEE_NEXT'").replace('"BLENDER_EEVEE"', '"BLENDER_EEVEE_NEXT"')
    return code


def _inject_gpu_boost(raw_code: str) -> str:
    """Sanitizes for Blender 4.2 and activates T4 OPTIX/CUDA GPU + EEVEE Next RT + AgX grading."""
    cleaned = _sanitize_blender_42_code(raw_code)
    patched = GPU_PRELUDE + "\n" + cleaned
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
        print(f"[ClawReel Blender 4.2] Attempt {attempt}/{max_retries} (xvfb={use_xvfb})")
        proc = subprocess.run(
            [*base_cmd, "blender", "--background", "--python-exit-code", "1", "--python", str(boosted_py)],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0 and video_out.exists() and video_out.stat().st_size > 0:
            return video_out

        err_log = (proc.stderr or "") + "\n" + (proc.stdout or "")
        if attempt < max_retries and router.models and get_gemini_api_keys():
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
    cq: int = 19,
) -> Path:
    ass_escaped = str(ass_path).replace("\\", "/").replace(":", "\\:")
    vf = (
        f"scale={target_w}:{target_h}:flags=lanczos,"
        f"unsharp=5:5:0.45:5:5:0.0,"
        f"ass={ass_escaped}"
    )
    af = "loudnorm=I=-16:TP=-1.5:LRA=11"
    nvenc_cmd = [
        "ffmpeg", "-y",
        "-stream_loop", "-1",
        "-i", str(scene_mp4),
        "-i", str(voice_mp3),
        "-vf", vf,
        "-af", af,
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "h264_nvenc",
        "-pix_fmt", "yuv420p",
        "-preset", "p5",
        "-cq", str(cq),
        "-c:a", "aac",
        "-b:a", "192k",
        "-movflags", "+faststart",
        "-shortest",
        str(out_mp4),
    ]
    proc = subprocess.run(nvenc_cmd, capture_output=True, text=True)
    if proc.returncode == 0 and out_mp4.exists() and out_mp4.stat().st_size > 0:
        return out_mp4

    cpu_cmd = [
        "ffmpeg", "-y",
        "-stream_loop", "-1",
        "-i", str(scene_mp4),
        "-i", str(voice_mp3),
        "-vf", vf,
        "-af", af,
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-preset", "medium",
        "-crf", str(cq),
        "-c:a", "aac",
        "-b:a", "192k",
        "-movflags", "+faststart",
        "-shortest",
        str(out_mp4),
    ]
    subprocess.run(cpu_cmd, check=True)
    return out_mp4


def _compress_for_telegram(src_mp4: Path, out_mp4: Path) -> Path:
    """Gentle re-encode to keep Telegram delivery under 48 MB without losing crispness."""
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(src_mp4),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "fast", "-crf", "27",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
            str(out_mp4),
        ],
        check=True,
    )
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


def _write_status(
    job_id: str,
    stage: str,
    progress: int,
    detail: str = "",
    extra: dict | None = None,
    repo_slug: str = "",
) -> dict:
    payload = {
        "job_id": job_id,
        "status": stage,
        "progress_pct": progress,
        "detail": detail,
        **(extra or {}),
    }
    # 1. Always write locally (Zero-Drive!)
    try:
        LOCAL_STATUS_DIR.mkdir(parents=True, exist_ok=True)
        (LOCAL_STATUS_DIR / f"{job_id}_status.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass

    # 2. Push status back to Zero-Drive GitHub Queue if GITHUB_TOKEN is available
    if os.environ.get("GITHUB_TOKEN", "").strip():
        try:
            from clawreel.github_queue import GitHubQueue

            GitHubQueue(repo_slug=repo_slug or None).write_status(job_id, payload)
        except Exception:
            pass

    # 3. Optional copy if Drive happens to be mounted
    if OPTIONAL_DRIVE_QUEUE_DIR.exists():
        try:
            (OPTIONAL_DRIVE_QUEUE_DIR / f"{job_id}_status.json").write_text(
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

    send_path = mp4_path
    final_size = size_mb
    if final_size > 48.0:
        try:
            compact = OUTPUT_DIR / f"{mp4_path.stem}_tg.mp4"
            _compress_for_telegram(mp4_path, compact)
            send_path = compact
            final_size = round(compact.stat().st_size / (1024 * 1024), 2)
        except Exception:
            pass

    if final_size > 49.0:
        _tg_ping(
            f"🎬 <b>{title}</b>\n"
            f"📦 Size ({final_size} MB) ከ 50 MB በላይ ነው — Colab Files ላይ ተቀምጧል: <code>{send_path}</code>"
        )
        return False

    with open(send_path, "rb") as vid:
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendVideo",
            data={
                "chat_id": chat_id,
                "caption": f"🎬 {title} ({final_size} MB)",
                "supports_streaming": "true",
            },
            files={"video": vid},
            timeout=180,
        )
    return resp.ok


def process_job(job_path: Path) -> dict:
    job = json.loads(job_path.read_text(encoding="utf-8"))
    job_id = job["job_id"]
    repo_slug = str(job.get("repo_slug") or os.environ.get("GITHUB_REPOSITORY", "")).strip()
    pkg = job["package"]
    title = pkg.get("title", job_id)
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    scene_py = WORK_DIR / "scene.py"
    scene_py.write_text(pkg["blenderScript"], encoding="utf-8")

    aspect = pkg.get("editPlan", {}).get("aspectRatio", "9:16")
    target_w, target_h = (1080, 1920) if aspect == "9:16" else (1920, 1080)

    _write_status(job_id, "rendering_3d", 20, "Colab T4 GPU running Blender 4.2", repo_slug=repo_slug)
    _tg_ping(f"🎨 <b>Colab 1/4 · Blender 4.2 High-Quality 3D Render ጀምሯል</b>\n🆔 <code>{job_id}</code> · <b>{title}</b>")

    router = ModelRouter(os.environ.get("CLAWREEL_MODEL_NAMES", pkg.get("modelUsed", "")))
    scene_mp4 = render_blender_with_autofix(scene_py, router)

    _write_status(job_id, "tts_and_subtitles", 65, "Generating Amharic TTS & Whisper subtitles", repo_slug=repo_slug)
    _tg_ping("🎙 <b>Colab 2/4 · ድምፅ (TTS) እና Subtitles በመስራት ላይ...</b>")
    narration = " ".join(s.get("narration", "") for s in pkg.get("scenes", []))
    voice_mp3 = synthesize_tts(narration, WORK_DIR / "voice.mp3")
    ass_path = build_whisper_subtitles(voice_mp3, WORK_DIR / "subs.ass")

    _write_status(job_id, "encoding_nvenc", 85, "FFmpeg NVENC final compositing (yuv420p + loudnorm)", repo_slug=repo_slug)
    final_mp4 = composite_nvenc(
        scene_mp4,
        voice_mp3,
        ass_path,
        OUTPUT_DIR / f"{job_id}_final.mp4",
        target_w=target_w,
        target_h=target_h,
    )

    size_mb = round(final_mp4.stat().st_size / (1024 * 1024), 2)

    drive_saved = ""
    if OPTIONAL_DRIVE_QUEUE_DIR.exists():
        try:
            drive_out = OPTIONAL_DRIVE_QUEUE_DIR / "outputs"
            drive_out.mkdir(parents=True, exist_ok=True)
            drive_video = drive_out / final_mp4.name
            shutil.copy2(final_mp4, drive_video)
            drive_saved = str(drive_video)
        except Exception:
            pass

    tg_sent = send_video_to_telegram(final_mp4, title, size_mb)
    if tg_sent:
        _tg_ping(f"✅ <b>3D ቪዲዮው በምርጥ ጥራት ተጠናቆ ተልኳል!</b> ({size_mb} MB)")

    return _write_status(
        job_id,
        "completed",
        100,
        f"Completed ({size_mb} MB, zero-drive)",
        {
            "size_mb": size_mb,
            "quality_preset": pkg.get("qualityPreset", "fast-real"),
            "final_path": str(final_mp4),
            "drive_path": drive_saved or None,
            "sent_to_telegram": tg_sent,
        },
        repo_slug=repo_slug,
    )
