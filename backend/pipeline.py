"""
Orquestração: ffmpeg → STT → LLM.
Emite eventos no Job para o frontend consumir via SSE.

Convenção de eventos:
  {"kind": "step", "key": "audio|stt|llm", "state": "active|done"}
  {"kind": "meta", "duration": <float>}
  {"kind": "done", "segments": [...], "speakers": [...]}
  {"kind": "error", "message": "..."}
"""
import asyncio
import json
import subprocess
from pathlib import Path

from .jobs import Job
from .settings import settings
from .stt import transcribe
from .llm import clean_segments


async def run_pipeline(job: Job) -> None:
    job.status = "processing"
    try:
        job.emit("step", {"key": "upload", "state": "done"})

        # 1) extrai áudio
        job.emit("step", {"key": "audio", "state": "active"})
        audio_path = job.source_path.with_name("audio.mp3")
        duration = await _extract_audio(job.source_path, audio_path)
        job.audio_path = audio_path
        job.duration = duration
        job.emit("meta", {"duration": duration})
        job.emit("step", {"key": "audio", "state": "done"})

        # 2) STT
        job.emit("step", {"key": "stt", "state": "active"})
        raw_segments, speakers = await transcribe(audio_path)
        job.emit("step", {"key": "stt", "state": "done", "count": len(raw_segments)})

        # 3) LLM
        job.emit("step", {"key": "llm", "state": "active"})
        cleaned = await clean_segments(raw_segments)
        job.emit("step", {"key": "llm", "state": "done"})

        job.segments = cleaned
        job.speakers = speakers
        job.status = "done"
        job.emit("done", {
            "duration": duration,
            "segments": cleaned,
            "speakers": speakers,
        })

        # persiste resultado
        (job.source_path.parent / "result.json").write_text(
            json.dumps({
                "duration": duration,
                "segments": cleaned,
                "speakers": speakers,
                "filename": job.filename,
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as exc:
        job.status = "error"
        job.error = str(exc)
        job.emit("error", {"message": str(exc)})


async def _extract_audio(src: Path, dst: Path) -> float:
    """Extrai áudio mono 16kHz MP3 e devolve duração em segundos."""
    cmd = [
        settings.FFMPEG_BIN, "-y",
        "-i", str(src),
        "-vn",
        "-ac", "1",
        "-ar", "16000",
        "-b:a", "64k",
        str(dst),
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg falhou: {stderr.decode(errors='ignore')[-500:]}")

    return await _probe_duration(dst)


async def _probe_duration(path: Path) -> float:
    probe = settings.FFMPEG_BIN.replace("ffmpeg", "ffprobe")
    proc = await asyncio.create_subprocess_exec(
        probe, "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(path),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    out, _ = await proc.communicate()
    try:
        return float(out.decode().strip())
    except ValueError:
        return 0.0
