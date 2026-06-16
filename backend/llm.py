"""
Cliente OpenRouter para limpeza/formatação da transcrição.

Estratégia (resolve a seção 3 do doc de arquitetura):
- enviamos JSON {segments: [{id, speaker, text}]}
- pedimos JSON com a MESMA estrutura, alterando APENAS "text"
- merge por id: start/end/speaker do STT permanecem intactos
- se um id desaparecer ou o batch falhar, mantemos o texto original
"""
import json
from copy import deepcopy

import httpx

from .settings import settings

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

SYSTEM_PROMPT = """Você é um editor sênior de consultoria revisando uma ata de reunião.
Sua tarefa: limpar a transcrição preservando o significado integral.

REGRAS RÍGIDAS:
1. Devolva EXATAMENTE a mesma estrutura JSON recebida, com os mesmos "id".
2. NÃO altere, NÃO adicione, NÃO remova nenhum id.
3. Edite APENAS o campo "text" de cada segmento.
4. Remova vícios de fala (né, tipo, ééé, hum, ahn), pigarros, repetições e hesitações.
5. PRESERVE: jargões de negócios, nomes próprios, números, datas, metodologias mencionadas.
6. Corrija pontuação e capitalização. Frases completas; não aglutine segmentos.
7. Se um segmento for só ruído (ex: "ahn", "hum"), substitua "text" por "".
8. NÃO interprete, NÃO resuma, NÃO adicione conclusões.

Devolva JSON: {"segments": [{"id": <int>, "text": "<limpo>"}]}"""


async def clean_segments(segments: list[dict]) -> list[dict]:
    """Aplica limpeza por LLM. Retorna novos segments (deepcopy) com text editado."""
    if not settings.OPENROUTER_API_KEY:
        raise RuntimeError("OPENROUTER_API_KEY ausente no .env")
    if not segments:
        return []

    out = deepcopy(segments)
    batch_size = max(5, settings.LLM_BATCH_SIZE)

    async with httpx.AsyncClient(timeout=180.0) as client:
        for i in range(0, len(out), batch_size):
            batch = out[i:i + batch_size]
            try:
                cleaned = await _clean_batch(client, batch)
            except Exception as exc:
                # falha de batch: mantém textos originais
                print(f"[llm] batch {i} falhou: {exc}")
                continue
            _merge_cleaned(out, cleaned, start_idx=i, end_idx=i + len(batch))

    return out


async def _clean_batch(client: httpx.AsyncClient, batch: list[dict]) -> dict:
    payload_in = {
        "segments": [
            {"id": s["id"], "speaker": s["speaker"], "text": s["text"]}
            for s in batch
        ]
    }
    body = {
        "model": settings.OPENROUTER_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(payload_in, ensure_ascii=False)},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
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
    """Substitui apenas o text dos ids retornados; o resto fica intacto."""
    by_id = {item.get("id"): item for item in cleaned.get("segments", []) if "id" in item}
    for j in range(start_idx, end_idx):
        orig = out[j]
        upd = by_id.get(orig["id"])
        if upd and "text" in upd:
            new_text = (upd["text"] or "").strip()
            # se virou string vazia, marcamos para o frontend filtrar opcionalmente
            orig["text_raw"] = orig["text"]
            orig["text"] = new_text
