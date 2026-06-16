# Atalia — Transcritor de Consultoria

MVP local. Frontend estático + backend FastAPI orquestrando FFmpeg → Deepgram → OpenRouter.

## Estrutura

```
.
├── index.html / styles.css / app.js   ← frontend (serve em qualquer http server)
├── backend/
│   ├── main.py        rotas FastAPI, static, SSE, Range
│   ├── pipeline.py    ffmpeg → STT → LLM
│   ├── stt.py         cliente Deepgram (Nova-2)
│   ├── llm.py         cliente OpenRouter + estratégia JSON id-preservada
│   ├── jobs.py        store de jobs em memória
│   └── settings.py    leitura do .env
├── requirements.txt
├── .env.example       → copie para .env e preencha
└── run.sh             boot (cria venv + uvicorn)
```

## Pré-requisitos

```bash
brew install ffmpeg     # macOS
python3 --version       # 3.10+
```

Chaves:
- Deepgram: https://console.deepgram.com  (Nova-2, ~$200 grátis)
- OpenRouter: https://openrouter.ai/keys  (adicione crédito; modelo padrão: Llama 3.1 70B)

## Rodando

```bash
./run.sh
# abre em http://127.0.0.1:8000
```

Na primeira execução o script cria `.venv`, instala deps e copia `.env.example` → `.env`.
Edite `.env` com suas chaves e rode de novo.

## Modos do frontend

- **Servido pelo backend** (http://localhost:8000): pipeline real (Deepgram + OpenRouter).
- **Aberto direto** (`open index.html` via file://): modo mock — mostra a UX com transcrição simulada.
- O botão **Carregar exemplo** é sempre mock — não consome créditos de API.

## Fluxo

1. `POST /api/jobs` recebe o vídeo (multipart).
2. Pipeline em background extrai áudio (FFmpeg) → MP3 16 kHz mono.
3. Envia ao Deepgram com `diarize=true`, `utterances=true`, `language=pt-BR`.
4. Recebe segmentos `{id, start, end, speaker, text}`.
5. Manda em batches ao OpenRouter pedindo JSON estrito; só o campo `text` é editado.
6. Merge por `id`: timestamps do STT permanecem intocados.
7. SSE `/api/jobs/{id}/events` alimenta a barra de progresso real.
8. `<video src="/api/jobs/{id}/video">` com Range para scrub.

## Estratégia anti-perda de timestamp

O LLM nunca recebe a transcrição como texto corrido. Recebe e devolve JSON `{segments: [{id, text}]}`. Se algum `id` desaparecer da resposta ou o batch falhar, mantemos o texto original daquele segmento.

## Trocar o modelo do LLM

Edite `OPENROUTER_MODEL` no `.env`. Opções equivalentes:
- `qwen/qwen-2.5-72b-instruct`
- `anthropic/claude-3.5-haiku`
- `meta-llama/llama-3.1-70b-instruct` (padrão)

## Endpoints úteis para debug

- `GET /api/health` → mostra qual provider está configurado e se ffmpeg foi encontrado.
- `GET /api/jobs/{id}` → estado e resultado final do job.

## Próximos passos sugeridos (v1.1)

- Renomear speakers na UI (Speaker 0 → "Cliente — Diretora").
- Persistir jobs em SQLite para sobreviver a restarts.
- Exportar `.docx` real (python-docx) no backend.
- Hospedar na VPS (Hostinger KVM 2) atrás de Caddy/Nginx.
