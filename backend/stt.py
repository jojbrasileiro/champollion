"""
Cliente Deepgram (Nova-2) com diarização.
Devolve segmentos no formato canônico do projeto:
  {id, start, end, speaker, text}
"""
from pathlib import Path

import httpx

from .settings import settings

DEEPGRAM_URL = "https://api.deepgram.com/v1/listen"


async def transcribe(audio_path: Path) -> tuple[list[dict], list[dict]]:
    if not settings.DEEPGRAM_API_KEY:
        raise RuntimeError("DEEPGRAM_API_KEY ausente no .env")

    params = {
        "model": settings.DEEPGRAM_MODEL,
        "language": settings.STT_LANGUAGE,
        "diarize": "true",
        "punctuate": "true",
        "smart_format": "true",
        "utterances": "true",
        "paragraphs": "true",
    }
    headers = {
        "Authorization": f"Token {settings.DEEPGRAM_API_KEY}",
        "Content-Type": "audio/mpeg",
    }

    async with httpx.AsyncClient(timeout=600.0) as client:
        with audio_path.open("rb") as f:
            resp = await client.post(
                DEEPGRAM_URL,
                params=params,
                headers=headers,
                content=f.read(),
            )
    resp.raise_for_status()
    data = resp.json()

    return _parse_deepgram(data)


def _parse_deepgram(data: dict) -> tuple[list[dict], list[dict]]:
    results = data.get("results", {})
    utterances = results.get("utterances") or []

    segments: list[dict] = []
    if utterances:
        for i, u in enumerate(utterances):
            speaker_idx = u.get("speaker", 0)
            segments.append({
                "id": i,
                "start": float(u.get("start", 0.0)),
                "end": float(u.get("end", 0.0)),
                "speaker": f"Speaker {speaker_idx}",
                "text": (u.get("transcript") or "").strip(),
            })
    else:
        # fallback: usa words com diarização
        try:
            words = results["channels"][0]["alternatives"][0]["words"]
        except (KeyError, IndexError):
            words = []
        segments = _group_words_by_speaker(words)

    speakers = _summarize_speakers(segments)
    return segments, speakers


def _group_words_by_speaker(words: list[dict]) -> list[dict]:
    segs: list[dict] = []
    cur: dict | None = None
    for w in words:
        sp = w.get("speaker", 0)
        wd = w.get("punctuated_word") or w.get("word") or ""
        if cur is None or cur["_sp"] != sp:
            if cur:
                segs.append(_finalize(cur, len(segs)))
            cur = {
                "_sp": sp,
                "start": float(w.get("start", 0.0)),
                "end": float(w.get("end", 0.0)),
                "words": [wd],
            }
        else:
            cur["end"] = float(w.get("end", cur["end"]))
            cur["words"].append(wd)
    if cur:
        segs.append(_finalize(cur, len(segs)))
    return segs


def _finalize(cur: dict, idx: int) -> dict:
    return {
        "id": idx,
        "start": cur["start"],
        "end": cur["end"],
        "speaker": f"Speaker {cur['_sp']}",
        "text": " ".join(cur["words"]).strip(),
    }


def _summarize_speakers(segments: list[dict]) -> list[dict]:
    totals: dict[str, float] = {}
    for s in segments:
        totals[s["speaker"]] = totals.get(s["speaker"], 0.0) + (s["end"] - s["start"])
    total = sum(totals.values()) or 1.0
    return [
        {"name": name, "seconds": round(sec, 2), "pct": round(sec * 100 / total)}
        for name, sec in sorted(totals.items(), key=lambda kv: -kv[1])
    ]
