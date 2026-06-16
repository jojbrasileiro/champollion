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
4. Remova APENAS vícios de fala isolados (né, tipo, ééé, hum, ahn) e pigarros
   sem palavras. NÃO remova palavras com significado, mesmo que pareçam
   fragmentos ou respostas muito curtas.
5. PRESERVE: jargões de negócios, nomes próprios, números, datas, áreas de
   atuação, profissões e metodologias mencionadas.
6. Corrija pontuação e capitalização. Frases completas; NÃO aglutine segmentos.
7. SOMENTE substitua "text" por "" quando o segmento for EXCLUSIVAMENTE ruído
   acústico ("ahn", "hum", "ahhh", riso sem palavras). Respostas curtas com
   significado ("sim", "não", "sobra", "claro", nomes de áreas como
   "medicina ocupacional") DEVEM ser preservadas integralmente.
8. NA DÚVIDA, mantenha o texto original sem alterar.
9. NÃO interprete, NÃO resuma, NÃO adicione conclusões suas.

Devolva JSON: {"segments": [{"id": <int>, "text": "<limpo>"}]}"""


NAME_INFERENCE_PROMPT = """Você está analisando uma transcrição de reunião onde os
interlocutores estão identificados como "Speaker 0", "Speaker 1" etc.

Sua tarefa: tentar identificar o NOME REAL de cada speaker a partir do contexto
da conversa (cumprimentos, menções diretas, apresentações).

REGRAS:
- Procure padrões fortes:
    "Oi, Maria, tudo bem?" dito por A → o interlocutor B é Maria.
    "Meu nome é João" dito por A → A é João.
    "A Andreia me passou..." → menção de terceiro, NÃO usar como identificação.
- Use APENAS evidências FORTES e diretas. Não invente nomes.
- Se não conseguir identificar um speaker com confiança, devolva o id original.
- Devolva JSON: {"speakers": {"Speaker 0": "<nome ou Speaker 0>", ...}}

Exemplo:
  Entrada: Speaker 0: "Bom dia, Maria"  /  Speaker 1: "Bom dia, João"
  Saída:   {"speakers": {"Speaker 0": "João", "Speaker 1": "Maria"}}
"""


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


async def infer_speaker_names(segments: list[dict]) -> dict[str, str]:
    """Tenta inferir nomes reais dos speakers a partir do contexto.
    Retorna mapa {'Speaker 0': 'Nome'} (ou id original se incerto)."""
    if not settings.OPENROUTER_API_KEY or not segments:
        return {}

    # monta texto compacto: speaker → text (limita por segurança de tokens)
    lines = []
    for s in segments[:80]:
        txt = (s.get("text") or s.get("text_raw") or "").strip()
        if txt:
            lines.append(f"{s['speaker']}: {txt}")
    transcript = "\n".join(lines)

    body = {
        "model": settings.OPENROUTER_MODEL,
        "messages": [
            {"role": "system", "content": NAME_INFERENCE_PROMPT},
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
