"""
FastAPI app: serve o frontend estático e expõe a API do orquestrador.

Rotas:
  GET  /                          → index.html
  GET  /api/health                → status + flags de provider
  POST /api/jobs                  → upload de vídeo (multipart) → {job_id}
  GET  /api/jobs/{id}             → resultado final (JSON)
  GET  /api/jobs/{id}/events      → SSE com progresso
  GET  /api/jobs/{id}/video       → vídeo com suporte a Range
"""
import asyncio
import json
import re
import shutil
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, UploadFile, File
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .jobs import store
from .llm import clean_segments, infer_speaker_names
from .pipeline import run_pipeline
from .settings import settings

app = FastAPI(title="Champollion", version="0.1.0")

FRONT_DIR = settings.PROJECT_ROOT


# ---------- API ----------
@app.get("/api/health")
async def health():
    return {
        "ok": True,
        "stt": "deepgram" if settings.DEEPGRAM_API_KEY else None,
        "llm": "openrouter" if settings.OPENROUTER_API_KEY else None,
        "model": settings.OPENROUTER_MODEL,
        "ffmpeg": _has_binary(settings.FFMPEG_BIN),
    }


@app.post("/api/jobs")
async def create_job(file: UploadFile = File(...)):
    if not file.filename:
        raise HTTPException(400, "Arquivo sem nome")

    ext = Path(file.filename).suffix.lower() or ".mp4"
    job_id_dir = settings.DATA_DIR / "tmp"
    job_id_dir.mkdir(parents=True, exist_ok=True)

    # cria job (gera id), depois move arquivo pra pasta definitiva
    placeholder = job_id_dir / file.filename
    job = store.create(filename=file.filename, source_path=placeholder)

    final_dir = settings.DATA_DIR / job.id
    final_dir.mkdir(parents=True, exist_ok=True)
    source_path = final_dir / f"source{ext}"

    with source_path.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    job.source_path = source_path

    # dispara pipeline em background
    asyncio.create_task(run_pipeline(job))

    return {"job_id": job.id, "filename": file.filename}


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str):
    job = store.get(job_id)
    if not job:
        raise HTTPException(404, "Job não encontrado")
    return {
        "id": job.id,
        "filename": job.filename,
        "status": job.status,
        "error": job.error,
        "duration": job.duration,
        "segments": job.segments,
        "speakers": job.speakers,
    }


@app.get("/api/jobs/{job_id}/events")
async def stream_events(job_id: str, request: Request):
    job = store.get(job_id)
    if not job:
        raise HTTPException(404, "Job não encontrado")

    async def gen():
        last = 0
        while True:
            if await request.is_disconnected():
                return
            while last < len(job.events):
                evt = job.events[last]
                yield f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"
                last += 1
            if job.status in ("done", "error"):
                return
            try:
                await asyncio.wait_for(job.wait_for_event(), timeout=15.0)
            except asyncio.TimeoutError:
                # keep-alive comment para não fechar a conexão
                yield ": keep-alive\n\n"

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@app.post("/api/jobs/{job_id}/reprocess")
async def reprocess(job_id: str):
    """Re-roda APENAS o LLM (clean + inferência de nomes) sobre raw_segments
    salvos em disco. Não chama Deepgram de novo."""
    result_path = settings.DATA_DIR / job_id / "result.json"
    if not result_path.exists():
        raise HTTPException(404, "Resultado anterior não encontrado")

    data = json.loads(result_path.read_text(encoding="utf-8"))
    raw_segments = data.get("raw_segments")
    if not raw_segments:
        raise HTTPException(
            409,
            "Este job não tem raw_segments salvos. Faça upload novamente para reprocessar."
        )

    cleaned = await clean_segments(raw_segments)
    name_map = await infer_speaker_names(cleaned)

    if name_map:
        from .pipeline import _apply_name_map, _apply_name_map_speakers
        cleaned = _apply_name_map(cleaned, name_map)
        speakers = _apply_name_map_speakers(data.get("speakers", []), name_map)
    else:
        speakers = data.get("speakers", [])

    payload = {
        **data,
        "segments": cleaned,
        "speakers": speakers,
        "name_map": name_map,
    }
    result_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # atualiza o job em memória se ainda estiver lá
    job = store.get(job_id)
    if job:
        job.segments = cleaned
        job.speakers = speakers

    return {
        "duration": data.get("duration"),
        "segments": cleaned,
        "speakers": speakers,
        "name_map": name_map,
    }


@app.get("/api/jobs/{job_id}/video")
async def get_video(job_id: str, request: Request):
    job = store.get(job_id)
    if not job:
        raise HTTPException(404, "Job não encontrado")
    path = job.source_path
    if not path or not path.exists():
        raise HTTPException(404, "Arquivo não encontrado")

    return _range_response(path, request)


# ---------- helpers ----------
def _has_binary(name: str) -> bool:
    return shutil.which(name) is not None


def _range_response(path: Path, request: Request) -> Response:
    file_size = path.stat().st_size
    range_header = request.headers.get("range")
    media_type = _guess_media(path.suffix)

    if not range_header:
        return FileResponse(path, media_type=media_type)

    m = re.match(r"bytes=(\d+)-(\d*)", range_header)
    if not m:
        return FileResponse(path, media_type=media_type)

    start = int(m.group(1))
    end = int(m.group(2)) if m.group(2) else file_size - 1
    end = min(end, file_size - 1)
    length = end - start + 1

    def iter_file():
        with path.open("rb") as f:
            f.seek(start)
            remaining = length
            chunk = 1024 * 256
            while remaining > 0:
                data = f.read(min(chunk, remaining))
                if not data:
                    break
                remaining -= len(data)
                yield data

    headers = {
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
    }
    return StreamingResponse(iter_file(), status_code=206, headers=headers, media_type=media_type)


def _guess_media(ext: str) -> str:
    return {
        ".mp4": "video/mp4",
        ".mov": "video/quicktime",
        ".mkv": "video/x-matroska",
        ".webm": "video/webm",
    }.get(ext.lower(), "application/octet-stream")


# ---------- static (registrado por último para não comer as rotas /api) ----------
@app.get("/")
async def index():
    return FileResponse(FRONT_DIR / "index.html")


app.mount("/", StaticFiles(directory=str(FRONT_DIR), html=False), name="static")
