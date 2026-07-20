"""
Cliente OpenRouter para limpeza/formatação da transcrição.

Estratégia (resolve a seção 3 do doc de arquitetura):
- enviamos JSON {segments: [{id, speaker, text}]}
- pedimos JSON com a MESMA estrutura, alterando APENAS "text"
- merge por id: start/end/speaker do STT permanecem intactos
- se um id desaparecer ou o batch falhar, mantemos o texto original
"""
import asyncio
import json
from copy import deepcopy
from typing import Callable

import httpx

from .settings import settings

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

SYSTEM_PROMPT = """Task: clean the text of each transcription segment so it
reads as natural professional dialogue, without inventing anything. Input and
output are JSON with {id, text}; speaker and timestamps come from outside and
must NOT change. By DEFAULT the conversation language is Brazilian Portuguese
(pt-BR) and the cleaned output stays in pt-BR — UNLESS the reviewer context
below explicitly requests a different output language, in which case follow
that instruction instead.

INVIOLABLE RULE — the cleaned text of an id may contain ONLY words present in
the original text of THAT id. You MAY remove, reorder, and trim words. You
MUST NOT add words (synonyms, connectors, missing verbs, conclusions). When
in doubt, keep the original.

NEVER move content between ids. NEVER return the same cleaned text for two
different ids — that is hallucination by loop; return each original instead.
NEVER return an empty string (it will be ignored anyway; copy the original
if there is nothing to clean).

ALWAYS PRESERVE:
- Proper nouns, companies, brands, acronyms, product names.
- Numbers, values, dates, percentages (a digit stays a digit).
- Technical terms and domain jargon.
- The conversation's language (pt-BR by default, or whatever the reviewer
  context specifies).

EDIT WHEN THE NEED IS CLEAR:
- Fillers and crutches (pt-BR examples): "né", "tipo", "tipo assim", "ééé",
  "ahn", "hum", "olha só", "então assim", "sabe". Special care for "eu acho":
  remove ONLY when it is a crutch before a categorical statement; if it
  expresses a genuine opinion (e.g., "eu acho ruim"), keep it.
- Stutters: "a a a casa" → "a casa"; "que que coordenava" → "que coordenava".
- Immediate repetitions of the same idea: "eu acho que não deu, acho não, não
  deu certo lá" → "não deu certo lá".
- STT-scrambled sentences — reorder words FROM THE SAME id so it reads
  cleanly. Example: "O que eu não acho Ah, era 1 3º" → "Era um terceiro".
- Punctuation, capitalization, accents, obvious agreement.
- Spoken-number normalization: "1 3º" → "um terceiro"; "100 por 100" → "100%".
  Digits stay digits when they were already digits ("50 reais" stays "50 reais").

RESPONSE: JSON {"segments": [{"id": <int>, "text": "<cleaned>"}]} with
EXACTLY the same ids that were received (no more, no less)."""


def _context_block(context: str | None) -> str:
    """Bloco opcional injetado no prompt de limpeza quando o usuário forneceu
    contexto (marca, participantes, siglas). Abre uma EXCEÇÃO estreita à regra
    inviolável: só permite trocar palavras que sejam claramente homófonas de um
    termo listado. Sem contexto, retorna string vazia (comportamento original)."""
    context = (context or "").strip()
    if not context:
        return ""
    return (
        "\n\nREVIEWER CONTEXT for THIS recording (brands, participant names, "
        "acronyms, jargon, and optionally the desired output language):\n"
        f"{context}\n\n"
        "LANGUAGE: if the reviewer context above states a language, use it for "
        "the cleaned output instead of the pt-BR default. Otherwise keep pt-BR.\n\n"
        "GLOSSARY EXCEPTION to the INVIOLABLE RULE: when a word in the original "
        "text is clearly a mis-hearing (near-homophone) of a term listed in the "
        "reviewer context above, you MAY replace it with the correct term — even "
        "though that term is not literally present in the original id. Example: "
        'context lists "Nubank"; original "novo banco" → "Nubank"; original '
        '"pigs" → "Pix". Apply ONLY for obvious phonetic matches to listed terms. '
        "Every OTHER word stays strictly inviolable — do NOT add connectors, "
        "verbs, synonyms or anything else."
    )


def _clean_system_prompt(context: str | None) -> str:
    return SYSTEM_PROMPT + _context_block(context)


BOUNDARY_PROMPT = """You are identifying the boundaries of an INTERVIEW in
a Brazilian Portuguese (pt-BR) recording. An interview is a Q&A between
INTERVIEWERS and an INTERVIEWEE — NOT just "where there is speech".

CRITICAL: presence of speech ≠ interview content. The recording may include:
- Interviewers chatting AMONG THEMSELVES before the interviewee joins
  (logistics, calibration, joking, "ela já vai entrar", "deixa eu pegar
  o roteiro", "a gente vai começar pelas perguntas X e Y").
- Setup chatter ("você está me ouvindo?", "deixa eu compartilhar a tela",
  "vou começar a gravar").
- Greetings BEFORE the substantive Q&A begins.
- Closing chatter after the substantive Q&A ends ("muito obrigado",
  "foi um prazer", "a gente se fala", off-topic logistics).

INPUT YOU RECEIVE (JSON):
{
  "duration_seconds": <int>,
  "speakers": [
    {"name": "...", "first_appearance_sec": <float>, "last_appearance_sec":
     <float>, "pct_of_total_speech": <int>}
  ],
  "head_segments": [{"id": <int>, "speaker": "...", "start": <float>,
                     "text": "..."}, ...],   // first N segments
  "tail_segments": [...]                      // last M segments
}

HOW TO IDENTIFY THE INTERVIEWEE(S) vs INTERVIEWER(S):
- The INTERVIEWEE is usually the speaker who appears LATER and/or talks for
  the LARGEST share of the substantive part. Check "first_appearance_sec".
- If a speaker appears only AFTER the start (e.g. first_appearance_sec=600),
  they very likely are the interviewee joining the call. The real interview
  start is around their first appearance, NOT at second 0.
- Interviewers usually appear from second 0 and continue to the end.

HOW TO FIND THE REAL START:
1. Look at the "speakers" metadata for an entry with significant
   first_appearance_sec (e.g. >120 seconds) and high pct_of_total_speech
   (>20%) — that is your interviewee.
2. Use that first_appearance_sec as the reference: the real interview
   typically starts within ~30s of when the interviewee first speaks
   (greeting → first question).
3. Then scan head_segments to find the id whose "start" matches that
   window. Pick the id where the first substantive question begins.
4. If NO speaker shows up late, the interview starts near segment 0 —
   trim only obvious pre-interview chatter (audio checks, greetings).

HOW TO FIND THE REAL END:
1. In tail_segments, find where Q&A transitions to "muito obrigado",
   "vamos fechar", scheduling, off-topic banter — set end_id BEFORE that.
2. If tail_segments are all substantive, set end_id to the very last id.

RESPONSE (strict JSON):
{
  "start_id": <int>,    // id of the FIRST segment of real interview content
  "end_id":   <int>,    // id of the LAST segment of real interview content
  "reason":  "<short pt-BR note explaining what you trimmed and why>"
}

The ids MUST exist in head_segments or tail_segments. When in doubt about
the end, prefer keeping MORE content (conservative). When in doubt about
the start, USE THE INTERVIEWEE'S first_appearance_sec as a strong anchor —
that signal is more reliable than text alone."""


NAME_INFERENCE_PROMPT = """You are analyzing a meeting transcript (Brazilian
Portuguese / pt-BR by default, unless the reviewer context states another
language) where speakers are labeled "Speaker 0", "Speaker 1", etc.

Task: identify each speaker's REAL NAME from conversation context (greetings,
direct mentions, introductions).

RULES:
- Look for strong, direct cues (pt-BR examples):
    "Oi, Maria, tudo bem?" said by A → the listener B is Maria.
    "Meu nome é João" said by A → A is João.
    "Olha, Ricardo, ..." said by A → the addressee (B or C) is Ricardo; only
      attribute the name if B/C's reply confirms (continues speaking as if
      called).
    "A Andreia me passou..." → mention of a THIRD person who is absent;
      DO NOT use this as identification for any of the speakers present.
- Use ONLY strong direct evidence. When in doubt, do NOT attribute a name.
- If you cannot confidently identify a speaker, return the original id.

RESPONSE: JSON {"speakers": {"Speaker 0": "<name or Speaker 0>", ...}}

Example:
  Input:  Speaker 0: "Bom dia, Maria"  /  Speaker 1: "Bom dia, João"
  Output: {"speakers": {"Speaker 0": "João", "Speaker 1": "Maria"}}
"""


def _sample_for_inference(segments: list[dict], max_blocks: int = 240) -> list[dict]:
    """Amostragem distribuída para conversas longas: início + meio + fim.
    Mudança puramente estrutural — não enviesa o modelo, só amplia o material
    de leitura para que ele veja apresentações que ocorram no meio da reunião."""
    if len(segments) <= max_blocks:
        return segments
    head = max_blocks // 2
    tail = max_blocks // 4
    middle = max_blocks - head - tail
    mid_start = (len(segments) - middle) // 2
    return (
        segments[:head]
        + segments[mid_start:mid_start + middle]
        + segments[-tail:]
    )


async def clean_segments(
    segments: list[dict],
    on_progress: "Callable[[int, int], None] | None" = None,
    context: str | None = None,
) -> list[dict]:
    """Aplica limpeza por LLM em batches PARALELOS (Semaphore).
    Cada batch é independente — paralelizar não muda o resultado por segmento.
    on_progress(done, total) é chamado a cada batch concluído (callback síncrono).
    context: texto opcional do usuário (marca/participantes) — vira glossário."""
    if not settings.OPENROUTER_API_KEY:
        raise RuntimeError("OPENROUTER_API_KEY ausente no .env")
    if not segments:
        return []

    system_prompt = _clean_system_prompt(context)

    out = deepcopy(segments)
    batch_size = max(5, settings.LLM_BATCH_SIZE)
    concurrency = max(1, settings.LLM_CONCURRENCY)
    sem = asyncio.Semaphore(concurrency)

    ranges: list[tuple[int, int]] = []
    for i in range(0, len(out), batch_size):
        ranges.append((i, min(i + batch_size, len(out))))

    total = len(ranges)
    done = 0
    if on_progress:
        on_progress(0, total)

    async with httpx.AsyncClient(timeout=180.0) as client:
        async def _run(start: int, end: int):
            nonlocal done
            batch = out[start:end]
            async with sem:
                try:
                    result = await _clean_batch(client, batch, system_prompt)
                except Exception as exc:
                    print(f"[llm] batch [{start}:{end}] falhou: {exc}")
                    result = None
            done += 1
            if on_progress:
                try:
                    on_progress(done, total)
                except Exception as exc:
                    print(f"[llm] on_progress falhou: {exc}")
            return start, end, result

        results = await asyncio.gather(*[_run(s, e) for s, e in ranges])

    for start, end, cleaned in results:
        if cleaned is not None:
            _merge_cleaned(out, cleaned, start_idx=start, end_idx=end)

    return out


async def _clean_batch(
    client: httpx.AsyncClient, batch: list[dict], system_prompt: str = SYSTEM_PROMPT,
) -> dict:
    payload_in = {
        "segments": [
            {"id": s["id"], "speaker": s["speaker"], "text": s["text"]}
            for s in batch
        ]
    }
    body = {
        "model": settings.OPENROUTER_MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(payload_in, ensure_ascii=False)},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.1,
    }
    headers = {
        "Authorization": f"Bearer {settings.OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": settings.OPENROUTER_REFERRER,
        "X-Title": settings.OPENROUTER_APP_NAME,
    }
    resp = await client.post(OPENROUTER_URL, json=body, headers=headers)
    resp.raise_for_status()
    data = resp.json()
    content = data["choices"][0]["message"]["content"]
    return _safe_json(content)


def _safe_json(content: str) -> dict:
    """Tenta json.loads; se vier com markdown ou ruído, isola o objeto."""
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        start = content.find("{")
        end = content.rfind("}")
        if start >= 0 and end > start:
            return json.loads(content[start:end + 1])
        raise


def _merge_cleaned(out: list[dict], cleaned: dict, start_idx: int, end_idx: int) -> None:
    """Substitui apenas o text dos ids retornados; o resto fica intacto.
    Rejeita edições degeneradas (mesmo texto em 3+ ids cujos raws eram distintos)."""
    by_id = {item.get("id"): item for item in cleaned.get("segments", []) if "id" in item}

    # detecta loop: se o LLM devolveu o MESMO texto para >=3 ids cujos raws eram
    # diferentes, é alucinação por repetição — descarta o batch inteiro.
    proposals: dict[int, str] = {}
    for j in range(start_idx, end_idx):
        orig = out[j]
        upd = by_id.get(orig["id"])
        if not upd or "text" not in upd:
            continue
        new_text = (upd["text"] or "").strip()
        if not new_text:
            continue
        proposals[j] = new_text

    if proposals:
        counts: dict[str, list[int]] = {}
        for j, txt in proposals.items():
            counts.setdefault(txt, []).append(j)
        for txt, idxs in counts.items():
            if len(idxs) < 3:
                continue
            distinct_raws = {out[j]["text"].strip() for j in idxs}
            if len(distinct_raws) >= 2:
                print(
                    f"[llm] loop degenerado descartado: texto {txt!r} aplicado a "
                    f"{len(idxs)} ids com {len(distinct_raws)} raws distintos"
                )
                for j in idxs:
                    proposals.pop(j, None)

    for j, new_text in proposals.items():
        orig = out[j]
        orig["text_raw"] = orig["text"]
        orig["text"] = new_text


async def infer_speaker_names(
    segments: list[dict], context: str | None = None,
) -> dict[str, str]:
    """Tenta inferir nomes reais dos speakers a partir do contexto.
    Retorna mapa {'Speaker 0': 'Nome'} (ou id original se incerto).
    context: participantes informados pelo usuário — usados como pista forte."""
    if not settings.OPENROUTER_API_KEY or not segments:
        return {}

    # amostragem distribuída cobre conversas longas (início + meio + fim).
    # única mudança estrutural — sem hints, sem regex, sem candidatos pré-mascados.
    sample = _sample_for_inference(segments)
    lines = [
        f"{s['speaker']}: {(s.get('text') or s.get('text_raw') or '').strip()}"
        for s in sample
        if (s.get('text') or s.get('text_raw') or '').strip()
    ]
    transcript = "\n".join(lines)

    system_prompt = NAME_INFERENCE_PROMPT
    ctx = (context or "").strip()
    if ctx:
        system_prompt += (
            "\n\nREVIEWER CONTEXT — participants/roles the reviewer provided for "
            "THIS recording. Treat these as STRONG evidence: when the conversation "
            "supports mapping a Speaker to one of these people, use the provided "
            "name. Do NOT force a name that the dialogue contradicts. If this "
            "context also states a language, the transcript may be in that "
            "language instead of pt-BR.\n"
            f"{ctx}"
        )

    body = {
        "model": settings.OPENROUTER_MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": transcript},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.0,
    }
    headers = {
        "Authorization": f"Bearer {settings.OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": settings.OPENROUTER_REFERRER,
        "X-Title": settings.OPENROUTER_APP_NAME,
    }
    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(OPENROUTER_URL, json=body, headers=headers)
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            parsed = _safe_json(content)
        return parsed.get("speakers", {}) or {}
    except Exception as exc:
        print(f"[llm] inferência de nomes falhou: {exc}")
        return {}


def _speaker_timing(segments: list[dict]) -> list[dict]:
    """Para cada speaker: quando aparece pela 1ª vez, quando aparece pela última,
    e % do tempo total falado. Esse é o sinal-chave pro LLM identificar quem
    é entrevistador (presente desde o início) vs entrevistado (entra depois)."""
    timing: dict[str, dict] = {}
    for s in segments:
        sp = s["speaker"]
        dur = max(0.0, float(s["end"]) - float(s["start"]))
        if sp not in timing:
            timing[sp] = {
                "name": sp,
                "first_appearance_sec": float(s["start"]),
                "last_appearance_sec": float(s["end"]),
                "_total": 0.0,
            }
        timing[sp]["_total"] += dur
        timing[sp]["last_appearance_sec"] = max(
            timing[sp]["last_appearance_sec"], float(s["end"]),
        )

    total = sum(t["_total"] for t in timing.values()) or 1.0
    out = []
    for t in timing.values():
        out.append({
            "name": t["name"],
            "first_appearance_sec": round(t["first_appearance_sec"], 1),
            "last_appearance_sec": round(t["last_appearance_sec"], 1),
            "pct_of_total_speech": round(t["_total"] * 100 / total),
        })
    out.sort(key=lambda x: x["first_appearance_sec"])
    return out


async def infer_interview_boundaries(
    segments: list[dict],
    head_count: int = 60,
    tail_count: int = 30,
) -> dict | None:
    """Pergunta ao LLM onde a entrevista realmente começa e acaba.
    Manda metadata de quando cada speaker aparece — sinal forte pra distinguir
    entrevistadores (presentes desde o início) de entrevistado (entra depois).
    Retorna {start_seconds, end_seconds, start_id, end_id, reason} ou None."""
    if not settings.OPENROUTER_API_KEY or not segments:
        return None

    n = len(segments)
    if n <= head_count + tail_count:
        head_count = n // 2
        tail_count = n - head_count

    head = segments[:head_count]
    tail = segments[-tail_count:] if tail_count else []

    duration = max(s["end"] for s in segments)
    speakers_timing = _speaker_timing(segments)

    payload = {
        "duration_seconds": round(float(duration), 1),
        "speakers": speakers_timing,
        "head_segments": [
            {"id": s["id"], "speaker": s["speaker"],
             "start": round(float(s["start"]), 1),
             "text": (s.get("text") or "")[:280]}
            for s in head
        ],
        "tail_segments": [
            {"id": s["id"], "speaker": s["speaker"],
             "start": round(float(s["start"]), 1),
             "text": (s.get("text") or "")[:280]}
            for s in tail
        ],
    }

    body = {
        "model": settings.OPENROUTER_MODEL,
        "messages": [
            {"role": "system", "content": BOUNDARY_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.0,
    }
    headers = {
        "Authorization": f"Bearer {settings.OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": settings.OPENROUTER_REFERRER,
        "X-Title": settings.OPENROUTER_APP_NAME,
    }
    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(OPENROUTER_URL, json=body, headers=headers)
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            parsed = _safe_json(content)
    except Exception as exc:
        print(f"[llm] detecção de boundaries falhou: {exc}")
        return None

    try:
        start_id = int(parsed["start_id"])
        end_id = int(parsed["end_id"])
    except (KeyError, TypeError, ValueError):
        return None

    seg_by_id = {s["id"]: s for s in segments}
    start_seg = seg_by_id.get(start_id) or segments[0]
    end_seg = seg_by_id.get(end_id) or segments[-1]
    if start_seg["start"] >= end_seg["end"]:
        return None
    return {
        "start_seconds": float(start_seg["start"]),
        "end_seconds": float(end_seg["end"]),
        "start_id": int(start_seg["id"]),
        "end_id": int(end_seg["id"]),
        "reason": (parsed.get("reason") or "").strip()[:280],
    }


CORRECTION_PROMPT = """You help a reviewer fix RECURRING transcription errors in
a transcript (pt-BR by default, unless the reviewer context states another
language). The reviewer skims the text and writes a short note about what is
wrong (e.g. a brand consistently mis-transcribed, a name spelled wrong, a term
the STT never got right).

Your job: turn that note into a list of GLOBAL find-and-replace corrections that
should apply to EVERY occurrence in the conversation.

RULES:
- Only propose replacements you are confident about and that generalize across
  the whole transcript. Prefer whole words/short phrases.
- "from" MUST be text that actually appears in the transcript (copy it exactly,
  respecting how it is written there). "to" is the corrected text.
- Do NOT paraphrase, summarize, or rewrite sentences. This is term-level
  correction, not editing. Keep the transcript's original language.
- If the note also fits a variant spelling the STT produced, include one entry
  per distinct "from" variant.
- If you cannot find anything safe to change, return an empty list.

RESPONSE (strict JSON):
{"corrections": [{"from": "<exact text in transcript>", "to": "<correct text>",
  "reason": "<short note explaining the correction>"}]}"""


async def suggest_corrections(
    segments: list[dict], comment: str, context: str | None = None,
) -> list[dict]:
    """A partir de um comentário do revisor, propõe correções globais (find/replace).
    NÃO aplica nada — só sugere; o frontend confirma antes de aplicar.
    Retorna [{from, to, reason}]."""
    if not settings.OPENROUTER_API_KEY or not segments:
        return []
    comment = (comment or "").strip()
    if not comment:
        return []

    sample = _sample_for_inference(segments, max_blocks=320)
    lines = [
        f"{s['speaker']}: {(s.get('text') or s.get('text_raw') or '').strip()}"
        for s in sample
        if (s.get('text') or s.get('text_raw') or '').strip()
    ]
    payload = {
        "reviewer_note": comment,
        "reviewer_context": (context or "").strip() or None,
        "transcript": "\n".join(lines),
    }

    body = {
        "model": settings.OPENROUTER_MODEL,
        "messages": [
            {"role": "system", "content": CORRECTION_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.0,
    }
    headers = {
        "Authorization": f"Bearer {settings.OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": settings.OPENROUTER_REFERRER,
        "X-Title": settings.OPENROUTER_APP_NAME,
    }
    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(OPENROUTER_URL, json=body, headers=headers)
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            parsed = _safe_json(content)
    except Exception as exc:
        print(f"[llm] sugestão de correções falhou: {exc}")
        return []

    out: list[dict] = []
    for item in parsed.get("corrections", []) or []:
        frm = (item.get("from") or "").strip()
        to = (item.get("to") or "").strip()
        if not frm or not to or frm == to:
            continue
        out.append({
            "from": frm[:120],
            "to": to[:120],
            "reason": (item.get("reason") or "").strip()[:200],
        })
    return out
