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
import time
from pathlib import Path

from copy import deepcopy

from .db import get_conn
from .jobs import Job
from .settings import settings
from .stt import transcribe as transcribe_deepgram
from .stt_assemblyai import transcribe as transcribe_assemblyai
from .stt_groq import transcribe as transcribe_groq
from .llm import clean_segments, infer_speaker_names


async def run_pipeline(job: Job) -> None:
    job.status = "processing"
    started = time.monotonic()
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

        # 2) STT — escolha do provider pela qualidade
        job.emit("step", {"key": "stt", "state": "active", "mode": job.quality_mode})
        raw_segments, speakers = await _stt_by_mode(audio_path, job.quality_mode)
        # merge determinístico: reduz fragmentação do STT antes do LLM
        merged_segments = merge_close_segments(raw_segments)
        job.emit(
            "step",
            {"key": "stt", "state": "done", "count": len(raw_segments),
             "merged_count": len(merged_segments)},
        )

        # 3) LLM (batches paralelos preservam o tempo)
        job.emit("step", {"key": "llm", "state": "active"})

        def _llm_progress(done: int, total: int) -> None:
            job.emit("llm_progress", {"done": done, "total": total})

        cleaned = await clean_segments(merged_segments, on_progress=_llm_progress)

        # 3b) inferência de nomes a partir do contexto
        name_map = await infer_speaker_names(cleaned)
        if name_map:
            cleaned = _apply_name_map(cleaned, name_map)

        # legenda é SEMPRE derivada dos segments finais — nunca de cópia anterior
        speakers = speakers_from_segments(cleaned)

        job.emit("step", {"key": "llm", "state": "done"})

        job.segments = cleaned
        job.speakers = speakers
        job.status = "done"
        processing_seconds = time.monotonic() - started
        job.emit("done", {
            "duration": duration,
            "processing_seconds": processing_seconds,
            "segments": cleaned,
            "speakers": speakers,
        })

        _save_result(job, duration, cleaned, speakers, raw_segments, name_map, processing_seconds)
        _persist_status(job, processing_seconds)
    except Exception as exc:
        job.status = "error"
        job.error = str(exc)
        job.emit("error", {"message": str(exc)})
        _persist_status(job, time.monotonic() - started)


def _persist_status(job: Job, processing_seconds: float) -> None:
    with get_conn() as c:
        c.execute(
            """UPDATE jobs
               SET status = ?, duration = ?, error = ?, processing_seconds = ?
               WHERE id = ?""",
            (job.status, job.duration, job.error, processing_seconds, job.id),
        )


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


async def _stt_by_mode(audio_path: Path, mode: str) -> tuple[list[dict], list[dict]]:
    """Provider único — AssemblyAI Universal (com fallback pra Deepgram).

    O parâmetro mode é mantido por compat com jobs antigos mas é ignorado.
    """
    del mode
    if settings.ASSEMBLYAI_API_KEY:
        return await transcribe_assemblyai(audio_path)
    if settings.DEEPGRAM_API_KEY:
        return await transcribe_deepgram(audio_path)
    # último recurso: Groq sem diarização (improvável que o usuário use isso)
    return await transcribe_groq(audio_path)


# thresholds do merge determinístico antes do LLM. Tunados para reuniões em PT-BR:
# Deepgram tende a quebrar em micro-pausas (0.4s) mesmo quando a pessoa segue falando.
_MERGE_MAX_GAP_SEC = 2.0           # silêncio máximo entre fragmentos para fundir
_MERGE_MAX_DURATION_SEC = 45.0     # bloco final não passa disso (mantém navegação)


def merge_close_segments(
    segments: list[dict],
    max_gap: float = _MERGE_MAX_GAP_SEC,
    max_duration: float = _MERGE_MAX_DURATION_SEC,
) -> list[dict]:
    """Funde segments consecutivos do MESMO speaker com pausa curta.

    Resolve a fragmentação do STT (mesma frase virando 2-3 timestamps) sem
    envolver o LLM — é determinístico, não pode alucinar.

    PRESERVAÇÃO DE FALA SOBREPOSTA: se houver QUALQUER segment de outro
    speaker intersectando a janela [cur.start, nxt.end], o merge é cancelado.
    Isso mantém o ritmo da conversa em entrevistas com cross-talk: uma
    interjeição curta de B entre duas falas de A faz com que as duas falas
    de A fiquem separadas (você consegue ver onde B entrou).
    """
    if not segments:
        return []

    n = len(segments)
    out: list[dict] = []
    cur = deepcopy(segments[0])
    cur_indices = {0}  # índices de segments já fundidos em cur

    for i in range(1, n):
        nxt = segments[i]
        gap = nxt["start"] - cur["end"]
        combined = nxt["end"] - cur["start"]
        same_speaker = nxt["speaker"] == cur["speaker"]

        # alguém de outro speaker intersecta a janela proposta?
        merge_start = cur["start"]
        merge_end = nxt["end"]
        has_concurrent = any(
            j != i
            and j not in cur_indices
            and segments[j]["speaker"] != cur["speaker"]
            and segments[j]["start"] < merge_end
            and segments[j]["end"] > merge_start
            for j in range(n)
        )

        can_merge = (
            same_speaker
            and 0 <= gap <= max_gap
            and combined <= max_duration
            and not has_concurrent
        )

        if can_merge:
            cur["end"] = nxt["end"]
            cur["text"] = f"{cur['text'].rstrip()} {nxt['text'].lstrip()}".strip()
            cur_indices.add(i)
        else:
            out.append(cur)
            cur = deepcopy(nxt)
            cur_indices = {i}

    out.append(cur)

    # renumera os ids pra ficarem sequenciais (clean_segments depende disso)
    for i, s in enumerate(out):
        s["id"] = i
    return out


def _apply_name_map(segments: list[dict], name_map: dict[str, str]) -> list[dict]:
    out = deepcopy(segments)
    for s in out:
        original = s["speaker"]
        new = name_map.get(original)
        if new and new != original:
            s["speaker_id"] = original  # preserva id do STT
            s["speaker"] = new
    return out


def speakers_from_segments(segments: list[dict]) -> list[dict]:
    """Source-of-truth da legenda. Soma a duração por speaker DOS SEGMENTS FINAIS.
    Garante que o que aparece no transcript é exatamente o que aparece na legenda."""
    totals: dict[str, float] = {}
    for s in segments:
        totals[s["speaker"]] = totals.get(s["speaker"], 0.0) + (s["end"] - s["start"])
    total = sum(totals.values()) or 1.0
    return [
        {"name": name, "seconds": round(sec, 2), "pct": round(sec * 100 / total)}
        for name, sec in sorted(totals.items(), key=lambda kv: -kv[1])
    ]


def _save_result(
    job: Job,
    duration: float,
    cleaned: list[dict],
    speakers: list[dict],
    raw_segments: list[dict],
    name_map: dict[str, str],
    processing_seconds: float,
) -> None:
    payload = {
        "duration": duration,
        "processing_seconds": processing_seconds,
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
