"""
Cliente Groq Whisper (large-v3-turbo).

API: POST https://api.groq.com/openai/v1/audio/transcriptions
Formato: multipart com 'file' + 'model' + 'response_format=verbose_json'

ATENÇÃO: a API do Whisper (Groq/OpenAI) NÃO faz diarização. Devolve segments
com texto e timestamps, mas todos saem como "Speaker 0". O usuário renomeia
manualmente — ou usamos diarização externa (Deepgram) em paralelo no modo
alta precisão.

Limite de tamanho: 25 MB no tier Free, 100 MB no tier pago. Quando o áudio
excede 24 MB, geramos automaticamente uma versão "lite" em 16 kbps mono.

Devolve no formato canônico do projeto:
  segments: [{id, start, end, speaker, text}]
  speakers: [{name, seconds, pct}]
"""
import asyncio
import subprocess
from pathlib import Path

import httpx

from .settings import settings

GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
_RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}
_GROQ_MAX_MB = 24.0  # margem de segurança sob o limite de 25 MB do Free


async def transcribe(audio_path: Path) -> tuple[list[dict], list[dict]]:
    if not settings.GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY ausente no .env")

    # se passar do limite, gera versão lite (16 kbps, ainda boa pra fala)
    upload_path = await _ensure_under_limit(audio_path)
    body = upload_path.read_bytes()
    data = await _post_with_retry(upload_path.name, body)
    return _parse_groq(data)


async def _ensure_under_limit(audio_path: Path) -> Path:
    size_mb = audio_path.stat().st_size / (1024 * 1024)
    if size_mb <= _GROQ_MAX_MB:
        return audio_path
    lite_path = audio_path.with_name("audio_lite.mp3")
    if lite_path.exists() and lite_path.stat().st_size / (1024 * 1024) <= _GROQ_MAX_MB:
        return lite_path
    print(
        f"[groq] áudio {size_mb:.1f} MB > {_GROQ_MAX_MB} MB; "
        f"gerando versão 16 kbps mono em {lite_path.name}"
    )
    proc = await asyncio.create_subprocess_exec(
        settings.FFMPEG_BIN, "-y",
        "-i", str(audio_path),
        "-vn",
        "-ac", "1",
        "-ar", "16000",
        "-b:a", "16k",
        "-codec:a", "libmp3lame",
        str(lite_path),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg re-encode falhou: {stderr.decode(errors='ignore')[-200:]}")
    new_mb = lite_path.stat().st_size / (1024 * 1024)
    print(f"[groq] versão lite: {new_mb:.1f} MB")
    return lite_path


async def _post_with_retry(filename: str, body: bytes) -> dict:
    max_retries = max(0, settings.STT_MAX_RETRIES)
    last_exc: Exception | None = None
    delay = 2.0

    for attempt in range(max_retries + 1):
        try:
            files = {
                "file": (filename, body, "audio/mpeg"),
                "model": (None, settings.GROQ_MODEL),
                "response_format": (None, "verbose_json"),
                "language": (None, _short_lang(settings.STT_LANGUAGE)),
                "temperature": (None, "0"),
            }
            headers = {"Authorization": f"Bearer {settings.GROQ_API_KEY}"}
            async with httpx.AsyncClient(timeout=600.0) as client:
                resp = await client.post(GROQ_URL, files=files, headers=headers)
            if resp.status_code in _RETRY_STATUS:
                raise httpx.HTTPStatusError(
                    f"Groq {resp.status_code}: {resp.text[:300]}",
                    request=resp.request, response=resp,
                )
            if not resp.is_success:
                # 4xx não-transiente → falha imediata com mensagem clara
                raise RuntimeError(
                    f"Groq retornou {resp.status_code}: {resp.text[:300]}"
                )
            return resp.json()
        except RuntimeError:
            raise  # não fazer retry de 4xx não-transiente
        except (httpx.HTTPStatusError, httpx.RequestError) as exc:
            last_exc = exc
            label = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
            if attempt == max_retries:
                break
            print(
                f"[groq] tentativa {attempt + 1}/{max_retries + 1} falhou "
                f"({label}); retry em {delay:.0f}s"
            )
            await asyncio.sleep(delay)
            delay *= 2
    raise last_exc if last_exc else RuntimeError("falha desconhecida no Groq")


def _short_lang(code: str) -> str:
    """Whisper espera código ISO-639-1 (pt, en). Aceita pt-BR e converte."""
    return code.split("-")[0].lower()


def _parse_groq(data: dict) -> tuple[list[dict], list[dict]]:
    segments: list[dict] = []
    for i, seg in enumerate(data.get("segments") or []):
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        segments.append({
            "id": i,
            "start": float(seg.get("start", 0.0)),
            "end": float(seg.get("end", 0.0)),
            "speaker": "Speaker 0",   # Whisper sem diarização — todos no mesmo bucket
            "text": text,
        })
    speakers = _summarize_speakers(segments)
    return segments, speakers


def _summarize_speakers(segments: list[dict]) -> list[dict]:
    totals: dict[str, float] = {}
    for s in segments:
        totals[s["speaker"]] = totals.get(s["speaker"], 0.0) + (s["end"] - s["start"])
    total = sum(totals.values()) or 1.0
    return [
        {"name": name, "seconds": round(sec, 2), "pct": round(sec * 100 / total)}
        for name, sec in sorted(totals.items(), key=lambda kv: -kv[1])
    ]
