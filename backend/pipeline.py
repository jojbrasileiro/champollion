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

from copy import deepcopy

from .jobs import Job
from .settings import settings
from .stt import transcribe
from .llm import clean_segments, infer_speaker_names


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

        # 3b) inferência de nomes (custo baixo, mesma etapa para a UI)
        name_map = await infer_speaker_names(cleaned)
        if name_map:
            cleaned = _apply_name_map(cleaned, name_map)
            speakers = _apply_name_map_speakers(speakers, name_map)

        job.emit("step", {"key": "llm", "state": "done"})

        job.segments = cleaned
        job.speakers = speakers
        job.status = "done"
        job.emit("done", {
            "duration": duration,
            "segments": cleaned,
            "speakers": speakers,
        })

        _save_result(job, duration, cleaned, speakers, raw_segments, name_map)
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


def _apply_name_map(segments: list[dict], name_map: dict[str, str]) -> list[dict]:
    out = deepcopy(segments)
    for s in out:
        original = s["speaker"]
        new = name_map.get(original)
        if new and new != original:
            s["speaker_id"] = original  # preserva id do STT
            s["speaker"] = new
    return out


def _apply_name_map_speakers(speakers: list[dict], name_map: dict[str, str]) -> list[dict]:
    out = deepcopy(speakers)
    for sp in out:
        original = sp["name"]
        new = name_map.get(original)
        if new and new != original:
            sp["id"] = original
            sp["name"] = new
    return out


def _save_result(
    job: Job,
    duration: float,
    cleaned: list[dict],
    speakers: list[dict],
    raw_segments: list[dict],
    name_map: dict[str, str],
) -> None:
    payload = {
        "duration": duration,
        "segments": cleaned,
        "speakers": speakers,
        "raw_segments": raw_segments,   # base para reprocessamento barato
        "name_map": name_map,
        "filename": job.filename,
    }
    (job.source_path.parent / "result.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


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
