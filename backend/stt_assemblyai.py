"""
Cliente AssemblyAI Universal com diarização (speaker_labels).

Fluxo da API:
  1) POST /v2/upload         devolve {"upload_url": "..."}
  2) POST /v2/transcript     {audio_url, speaker_labels: true, language_code: "pt"}
                             devolve {"id": "..."}
  3) GET  /v2/transcript/{id}  polling até status == "completed" | "error"

Devolve no formato canônico do projeto:
  segments: [{id, start, end, speaker, text}]
  speakers: [{name, seconds, pct}]

Speakers vêm como "A", "B", "C" — convertemos para "Speaker 0", "Speaker 1"
para manter compatibilidade com infer_speaker_names.
"""
import asyncio
from pathlib import Path

import httpx

from .settings import settings

BASE_URL = "https://api.assemblyai.com/v2"
_UPLOAD_URL = f"{BASE_URL}/upload"
_TRANSCRIPT_URL = f"{BASE_URL}/transcript"

_RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}
_POLL_INTERVAL_SEC = 3.0
_POLL_TIMEOUT_SEC = 1800.0  # 30 min — áudios longos demoram


async def transcribe(audio_path: Path) -> tuple[list[dict], list[dict]]:
    if not settings.ASSEMBLYAI_API_KEY:
        raise RuntimeError("ASSEMBLYAI_API_KEY ausente no .env")

    headers = {"Authorization": settings.ASSEMBLYAI_API_KEY}
    body = audio_path.read_bytes()

    async with httpx.AsyncClient(timeout=600.0) as client:
        upload_url = await _upload(client, headers, body)
        transcript_id = await _submit(client, headers, upload_url)
        data = await _poll(client, headers, transcript_id)

    return _parse_assemblyai(data)


async def _upload(client: httpx.AsyncClient, headers: dict, body: bytes) -> str:
    resp = await _post_with_retry(
        client, _UPLOAD_URL,
        headers={**headers, "Content-Type": "application/octet-stream"},
        content=body,
    )
    return resp["upload_url"]


async def _submit(client: httpx.AsyncClient, headers: dict, audio_url: str) -> str:
    payload = {
        "audio_url": audio_url,
        "speaker_labels": True,
        # ativa segmentação avançada — quebra utterances quando há troca de speaker
        # no meio da fala (cobre casos como "Sou. Conhece ela?" + resposta do outro)
        "speaker_options": {"advanced_speaker_segmentation": True},
        "language_code": _normalize_lang(settings.STT_LANGUAGE),
        # API nova: speech_models (plural, array). speech_model está deprecated.
        "speech_models": [settings.ASSEMBLYAI_MODEL],
        "punctuate": True,
        "format_text": True,
    }
    resp = await _post_with_retry(
        client, _TRANSCRIPT_URL,
        headers={**headers, "Content-Type": "application/json"},
        json=payload,
    )
    return resp["id"]


async def _poll(client: httpx.AsyncClient, headers: dict, transcript_id: str) -> dict:
    url = f"{_TRANSCRIPT_URL}/{transcript_id}"
    elapsed = 0.0
    while elapsed < _POLL_TIMEOUT_SEC:
        try:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPError as exc:
            print(f"[assemblyai] polling falhou ({exc}); tentando novamente")
            await asyncio.sleep(_POLL_INTERVAL_SEC)
            elapsed += _POLL_INTERVAL_SEC
            continue

        status = data.get("status")
        if status == "completed":
            return data
        if status == "error":
            raise RuntimeError(f"AssemblyAI erro: {data.get('error', 'desconhecido')}")
        # queued | processing — continua polling
        await asyncio.sleep(_POLL_INTERVAL_SEC)
        elapsed += _POLL_INTERVAL_SEC

    raise RuntimeError(f"AssemblyAI timeout após {_POLL_TIMEOUT_SEC:.0f}s")


async def _post_with_retry(
    client: httpx.AsyncClient,
    url: str,
    headers: dict,
    content: bytes | None = None,
    json: dict | None = None,
) -> dict:
    max_retries = max(0, settings.STT_MAX_RETRIES)
    last_exc: Exception | None = None
    delay = 2.0
    for attempt in range(max_retries + 1):
        try:
            kwargs = {"headers": headers}
            if content is not None:
                kwargs["content"] = content
            if json is not None:
                kwargs["json"] = json
            resp = await client.post(url, **kwargs)
            if resp.status_code in _RETRY_STATUS:
                raise httpx.HTTPStatusError(
                    f"AssemblyAI {resp.status_code}: {resp.text[:300]}",
                    request=resp.request, response=resp,
                )
            if not resp.is_success:
                # 4xx não-transientes: mensagem detalhada e ABORTA (sem retry)
                raise RuntimeError(
                    f"AssemblyAI {resp.status_code} em {url}: {resp.text[:500]}"
                )
            return resp.json()
        except RuntimeError:
            raise  # não retry de erro de payload — vai sempre falhar igual
        except (httpx.HTTPStatusError, httpx.RequestError) as exc:
            last_exc = exc
            if attempt == max_retries:
                break
            print(
                f"[assemblyai] tentativa {attempt + 1}/{max_retries + 1} "
                f"falhou ({exc}); retry em {delay:.0f}s"
            )
            await asyncio.sleep(delay)
            delay *= 2
    raise last_exc if last_exc else RuntimeError("falha desconhecida no AssemblyAI")


def _normalize_lang(code: str) -> str:
    """AssemblyAI Universal usa "pt" para português; aceita "pt-BR" e converte."""
    return code.split("-")[0].lower()


def _parse_assemblyai(data: dict) -> tuple[list[dict], list[dict]]:
    utterances = data.get("utterances") or []
    segments: list[dict] = []
    speaker_index: dict[str, int] = {}  # "A" → 0, "B" → 1, ...

    for i, u in enumerate(utterances):
        raw_speaker = (u.get("speaker") or "A").strip()
        if raw_speaker not in speaker_index:
            speaker_index[raw_speaker] = len(speaker_index)
        idx = speaker_index[raw_speaker]
        segments.append({
            "id": i,
            "start": float(u.get("start", 0)) / 1000.0,   # ms → s
            "end": float(u.get("end", 0)) / 1000.0,
            "speaker": f"Speaker {idx}",
            "text": (u.get("text") or "").strip(),
            # palavras que o STT não ouviu bem — base do "ponto a revisar".
            # guardamos só as abaixo do limiar (não a lista inteira) pra não
            # inchar o result.json.
            "low_conf": _low_conf_words(u),
        })

    if not segments:
        # áudio sem utterances diarizadas — cai pro texto inteiro como Speaker 0
        text = (data.get("text") or "").strip()
        if text:
            duration_s = float(data.get("audio_duration") or 0.0)
            segments.append({
                "id": 0, "start": 0.0, "end": duration_s,
                "speaker": "Speaker 0", "text": text,
            })

    speakers = _summarize_speakers(segments)
    return segments, speakers


def _low_conf_words(utterance: dict) -> list[dict]:
    """Palavras candidatas a incertas: abaixo do limiar, com o confidence junto.

    Guardamos {"w": palavra_normalizada, "c": confidence} porque o teto global
    de flags (aplicado no pipeline) precisa ranquear as PIORES entre toda a
    conversa — só o limiar não basta. Deduplicamos por palavra mantendo o menor
    confidence. Como a limpeza do LLM só REMOVE/reordena (nunca inventa), a
    palavra que sobreviver ainda aparece no texto final e pode ser destacada por
    match de string, sem depender de offsets.
    """
    threshold = settings.STT_LOW_CONF_THRESHOLD
    best: dict[str, float] = {}
    for w in utterance.get("words") or []:
        try:
            conf = float(w.get("confidence"))
        except (TypeError, ValueError):
            continue
        if conf >= threshold:
            continue
        token = (w.get("text") or "").strip().strip(".,;:!?\"'()[]—–-").lower()
        if len(token) < 2:  # ignora pontuação e monossílabos ruidosos
            continue
        if token not in best or conf < best[token]:
            best[token] = conf
    return [{"w": t, "c": round(c, 4)} for t, c in best.items()]


def _summarize_speakers(segments: list[dict]) -> list[dict]:
    totals: dict[str, float] = {}
    for s in segments:
        totals[s["speaker"]] = totals.get(s["speaker"], 0.0) + (s["end"] - s["start"])
    total = sum(totals.values()) or 1.0
    return [
        {"name": name, "seconds": round(sec, 2), "pct": round(sec * 100 / total)}
        for name, sec in sorted(totals.items(), key=lambda kv: -kv[1])
    ]
