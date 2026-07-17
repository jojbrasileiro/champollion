"""
FastAPI app: serve o frontend estático + API multi-usuário.

Rotas auth:
  POST /api/auth/login              email/senha → cookie de sessão
  POST /api/auth/logout
  GET  /api/me                      → usuário atual

Rotas jobs (todas exigem auth + ownership):
  GET  /api/jobs                    lista de jobs do usuário
  POST /api/jobs                    upload de vídeo
  GET  /api/jobs/{id}               estado/resultado
  PATCH /api/jobs/{id}              renomeia título
  DELETE /api/jobs/{id}
  POST /api/jobs/{id}/reprocess     re-roda LLM
  GET  /api/jobs/{id}/events        SSE de progresso
  GET  /api/jobs/{id}/video         vídeo com Range

Utilitários:
  GET  /api/health
"""
import asyncio
import json
import re
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import (
    Cookie, Depends, FastAPI, File, Form, HTTPException, Request, Response,
    UploadFile,
)
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .auth import (
    COOKIE_NAME, authenticate, clear_session_cookie, create_session,
    current_user, delete_session, set_session_cookie,
)
from .cleanup import cleanup_loop, sweep
from .db import get_conn, init_db
from .jobs import Job, store
from .llm import (
    clean_segments, infer_interview_boundaries, infer_speaker_names,
    suggest_corrections,
)
from .pipeline import (
    _apply_name_map, _apply_one_correction, apply_corrections,
    cap_uncertainty_flags, merge_close_segments, run_pipeline,
    speakers_from_segments,
)
from .settings import settings

FRONT_DIR = settings.PROJECT_ROOT
JOB_TTL_SECONDS = 24 * 3600  # 24h


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    await sweep()  # uma varredura imediata
    task = asyncio.create_task(cleanup_loop())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(title="Champollion", version="0.2.0", lifespan=lifespan)


# ---------- health ----------
@app.get("/api/health")
async def health():
    has_aai = bool(settings.ASSEMBLYAI_API_KEY)
    has_dg = bool(settings.DEEPGRAM_API_KEY)
    has_gq = bool(settings.GROQ_API_KEY)
    # equilibrado usa AssemblyAI por padrão; cai pra Deepgram se faltar a key
    equilibrado_ok = has_aai or has_dg
    equilibrado_provider = (
        "assemblyai" if has_aai else "deepgram" if has_dg else None
    )
    return {
        "ok": True,
        "stt_assemblyai": has_aai,
        "stt_assemblyai_model": settings.ASSEMBLYAI_MODEL if has_aai else None,
        "stt_deepgram": has_dg,
        "stt_deepgram_model": settings.DEEPGRAM_MODEL if has_dg else None,
        "stt_groq": has_gq,
        "stt_groq_model": settings.GROQ_MODEL if has_gq else None,
        "equilibrado_provider": equilibrado_provider,
        "llm": "openrouter" if settings.OPENROUTER_API_KEY else None,
        "llm_model": settings.OPENROUTER_MODEL,
        "ffmpeg": shutil.which(settings.FFMPEG_BIN) is not None,
        "transcription_available": equilibrado_ok,
    }


# ---------- auth ----------
@app.post("/api/auth/login")
async def login(payload: dict, response: Response):
    user = authenticate(payload.get("email", ""), payload.get("password", ""))
    if not user:
        raise HTTPException(401, "Email ou senha incorretos")
    token = create_session(user["id"])
    set_session_cookie(response, token)
    return {"email": user["email"]}


@app.post("/api/auth/logout")
async def logout(response: Response, cmp_session: str | None = Cookie(default=None)):
    delete_session(cmp_session)
    clear_session_cookie(response)
    return {"ok": True}


@app.get("/api/me")
async def me(user: dict = Depends(current_user)):
    return {"id": user["id"], "email": user["email"]}


# ---------- jobs: lista ----------
@app.get("/api/jobs")
async def list_jobs(user: dict = Depends(current_user)):
    now = int(time.time())
    with get_conn() as c:
        rows = c.execute(
            """SELECT id, filename, title, duration, processing_seconds,
                      status, created_at, expires_at
               FROM jobs
               WHERE user_id = ? AND expires_at > ?
               ORDER BY created_at DESC""",
            (user["id"], now),
        ).fetchall()
    return [dict(r) for r in rows]


# ---------- jobs: upload ----------
@app.post("/api/jobs")
async def create_job(
    file: UploadFile = File(...),
    quality_mode: str = Form("equilibrado"),
    context: str = Form(""),
    user: dict = Depends(current_user),
):
    if not file.filename:
        raise HTTPException(400, "Arquivo sem nome")
    # quality_mode é legado — sempre usamos o pipeline com diarização
    quality_mode = "equilibrado"
    context = (context or "").strip()[:4000]
    if not (settings.ASSEMBLYAI_API_KEY or settings.DEEPGRAM_API_KEY):
        raise HTTPException(
            400, "Configurar ASSEMBLYAI_API_KEY (ou DEEPGRAM_API_KEY) no .env",
        )

    ext = Path(file.filename).suffix.lower() or ".mp4"

    placeholder = settings.DATA_DIR / "tmp" / file.filename
    placeholder.parent.mkdir(parents=True, exist_ok=True)
    job = store.create(
        filename=file.filename,
        source_path=placeholder,
        user_id=user["id"],
        quality_mode=quality_mode,
        context=context,
    )

    final_dir = settings.DATA_DIR / job.id
    final_dir.mkdir(parents=True, exist_ok=True)
    source_path = final_dir / f"source{ext}"
    with source_path.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    job.source_path = source_path

    # registra no DB
    now = int(time.time())
    with get_conn() as c:
        c.execute(
            """INSERT INTO jobs (id, user_id, filename, title, status, created_at, expires_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (job.id, user["id"], file.filename, _default_title(file.filename),
             "queued", now, now + JOB_TTL_SECONDS),
        )

    asyncio.create_task(run_pipeline(job))
    return {"job_id": job.id, "filename": file.filename}


# ---------- jobs: leitura (com fallback no disco) ----------
@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str, user: dict = Depends(current_user)):
    meta = _load_job_meta(job_id, user["id"])
    job_mem = store.get(job_id)
    if job_mem and job_mem.user_id == user["id"]:
        return _job_to_dict(job_mem, meta)
    # fallback: disco
    result = _load_result_from_disk(job_id)
    if result:
        return {
            "id": job_id,
            "filename": meta["filename"],
            "title": meta.get("title") or meta["filename"],
            "status": meta["status"],
            "error": meta.get("error"),
            "duration": meta.get("duration") or result.get("duration", 0),
            "processing_seconds": meta.get("processing_seconds") or result.get("processing_seconds"),
            "segments": cap_uncertainty_flags(result.get("segments", [])),
            "speakers": result.get("speakers", []),
            "trim": result.get("trim"),
            "context": result.get("context", ""),
            "expires_at": meta["expires_at"],
        }
    return {
        "id": job_id,
        "filename": meta["filename"],
        "title": meta.get("title") or meta["filename"],
        "status": meta["status"],
        "error": meta.get("error"),
        "duration": meta.get("duration") or 0,
        "processing_seconds": meta.get("processing_seconds"),
        "segments": [],
        "speakers": [],
        "trim": None,
        "context": "",
        "expires_at": meta["expires_at"],
    }


@app.patch("/api/jobs/{job_id}")
async def rename_job(job_id: str, payload: dict, user: dict = Depends(current_user)):
    _load_job_meta(job_id, user["id"])  # 403/404 se não for dono
    title = (payload.get("title") or "").strip()[:120]
    if not title:
        raise HTTPException(400, "Título vazio")
    with get_conn() as c:
        c.execute("UPDATE jobs SET title = ? WHERE id = ?", (title, job_id))
    return {"ok": True, "title": title}


@app.delete("/api/jobs/{job_id}")
async def delete_job(job_id: str, user: dict = Depends(current_user)):
    _load_job_meta(job_id, user["id"])
    job_dir = settings.DATA_DIR / job_id
    if job_dir.exists():
        shutil.rmtree(job_dir, ignore_errors=True)
    with get_conn() as c:
        c.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
    return {"ok": True}


# ---------- reprocess ----------
@app.post("/api/jobs/{job_id}/reprocess")
async def reprocess(job_id: str, user: dict = Depends(current_user)):
    """Re-roda o LLM sobre raw_segments salvos em disco.
    Devolve imediatamente; progresso flui pelo mesmo SSE do upload.
    """
    meta = _load_job_meta(job_id, user["id"])
    result_path = settings.DATA_DIR / job_id / "result.json"
    if not result_path.exists():
        raise HTTPException(404, "Resultado anterior não encontrado")

    data = json.loads(result_path.read_text(encoding="utf-8"))
    if not data.get("raw_segments"):
        raise HTTPException(409, "Sem raw_segments — refaça o upload.")

    job_mem = store.get(job_id)
    if job_mem is None:
        job_dir = settings.DATA_DIR / job_id
        candidates = list(job_dir.glob("source.*"))
        job_mem = Job(
            id=job_id,
            filename=meta["filename"],
            source_path=candidates[0] if candidates else job_dir,
            user_id=user["id"],
            quality_mode="equilibrado",
        )
        store.register(job_mem)
    else:
        # reset do canal pra SSE pegar só os eventos novos
        job_mem.events.clear()
        job_mem.status = "queued"
        job_mem.error = None

    with get_conn() as c:
        c.execute(
            "UPDATE jobs SET status = ?, error = ? WHERE id = ?",
            ("processing", None, job_id),
        )

    asyncio.create_task(_run_reprocess(job_mem, data, result_path))
    return {"job_id": job_id}


async def _run_reprocess(job: Job, data: dict, result_path: Path) -> None:
    job.status = "processing"
    started = time.monotonic()
    try:
        duration = float(data.get("duration") or 0.0)
        job.duration = duration

        # etapas já feitas no upload original — emite done imediato
        for key in ("upload", "audio", "stt"):
            job.emit("step", {"key": key, "state": "done"})
        job.emit("meta", {"duration": duration})

        job.emit("step", {"key": "llm", "state": "active"})
        raw_segments = data["raw_segments"]
        # mesmo merge determinístico do pipeline original (idempotente em raws
        # já mesclados antes — não há harm em re-aplicar)
        merged_segments = merge_close_segments(raw_segments)

        def _llm_progress(done: int, total: int) -> None:
            job.emit("llm_progress", {"done": done, "total": total})

        context = (data.get("context") or "").strip()
        cleaned = await clean_segments(
            merged_segments, on_progress=_llm_progress, context=context,
        )
        name_map = await infer_speaker_names(cleaned, context=context)
        if name_map:
            cleaned = _apply_name_map(cleaned, name_map)
        cap_uncertainty_flags(cleaned)
        # re-aplica a camada de correções globais por cima da limpeza nova
        cleaned, _ = apply_corrections(cleaned, data.get("corrections"))
        speakers = speakers_from_segments(cleaned)
        job.emit("step", {"key": "llm", "state": "done"})

        job.segments = cleaned
        job.speakers = speakers
        job.status = "done"
        processing_seconds = time.monotonic() - started

        payload = {**data, "segments": cleaned, "speakers": speakers, "name_map": name_map}
        result_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8",
        )

        with get_conn() as c:
            c.execute(
                """UPDATE jobs
                   SET status = ?, processing_seconds = ?, error = ?
                   WHERE id = ?""",
                ("done", processing_seconds, None, job.id),
            )

        job.emit("done", {
            "duration": duration,
            "processing_seconds": processing_seconds,
            "segments": cleaned,
            "speakers": speakers,
        })
    except Exception as exc:
        job.status = "error"
        job.error = str(exc)
        job.emit("error", {"message": str(exc)})
        with get_conn() as c:
            c.execute(
                "UPDATE jobs SET status = ?, error = ? WHERE id = ?",
                ("error", str(exc), job.id),
            )


# ---------- trim (corte de início/fim) ----------
@app.post("/api/jobs/{job_id}/detect-boundaries")
async def detect_boundaries(job_id: str, user: dict = Depends(current_user)):
    """LLM sugere onde a entrevista realmente começa e termina."""
    _load_job_meta(job_id, user["id"])
    data = _load_result_from_disk(job_id) or {}
    segments = data.get("segments") or []
    if not segments:
        raise HTTPException(409, "Job ainda sem segments processados")

    boundaries = await infer_interview_boundaries(segments)
    if not boundaries:
        return {"detected": False}
    return {"detected": True, **boundaries}


@app.patch("/api/jobs/{job_id}/trim")
async def update_trim(
    job_id: str, payload: dict, user: dict = Depends(current_user),
):
    """Persiste {trim: {start, end, source}} no result.json.
    Aceita {start: null, end: null} para limpar."""
    _load_job_meta(job_id, user["id"])
    result_path = settings.DATA_DIR / job_id / "result.json"
    if not result_path.exists():
        raise HTTPException(404, "Resultado ainda não disponível")
    data = json.loads(result_path.read_text(encoding="utf-8"))

    start = payload.get("start")
    end = payload.get("end")
    source = payload.get("source") or "manual"
    if start is None and end is None:
        data.pop("trim", None)
    else:
        try:
            start_f = float(start) if start is not None else 0.0
            end_f = float(end) if end is not None else float(data.get("duration", 0))
        except (TypeError, ValueError):
            raise HTTPException(400, "start/end inválidos")
        if start_f < 0 or end_f <= start_f:
            raise HTTPException(400, "intervalo inválido")
        data["trim"] = {
            "start": round(start_f, 2),
            "end": round(end_f, 2),
            "source": source if source in ("manual", "auto") else "manual",
        }
    result_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    return {"ok": True, "trim": data.get("trim")}


# ---------- correções globais ----------
@app.post("/api/jobs/{job_id}/corrections")
async def add_correction(
    job_id: str, payload: dict, user: dict = Depends(current_user),
):
    """Aplica UMA correção global e a persiste na camada de correções do job.
    body: {type: "replace"|"speaker", from, to}. A correção passa a ser
    re-aplicada em todo reprocessamento."""
    _load_job_meta(job_id, user["id"])
    result_path = settings.DATA_DIR / job_id / "result.json"
    if not result_path.exists():
        raise HTTPException(404, "Resultado ainda não disponível")
    data = json.loads(result_path.read_text(encoding="utf-8"))

    ctype = (payload.get("type") or "replace").strip()
    frm = (payload.get("from") or "").strip()
    to = (payload.get("to") or "").strip()
    if ctype not in ("replace", "speaker"):
        raise HTTPException(400, "type inválido")
    if not frm or not to:
        raise HTTPException(400, "from/to obrigatórios")
    if frm == to:
        raise HTTPException(400, "from e to são iguais")

    corr = {"type": ctype, "from": frm[:120], "to": to[:120]}
    segments = data.get("segments") or []
    count = _apply_one_correction(segments, corr)
    if count == 0:
        raise HTTPException(409, "Nenhum trecho corresponde — nada foi alterado")

    corr["count"] = count
    data.setdefault("corrections", []).append(corr)
    data["segments"] = segments
    data["speakers"] = speakers_from_segments(segments)
    result_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8",
    )

    # mantém o job em memória em sincronia, se existir
    job_mem = store.get(job_id)
    if job_mem is not None:
        job_mem.segments = segments
        job_mem.speakers = data["speakers"]

    return {
        "ok": True,
        "count": count,
        "segments": segments,
        "speakers": data["speakers"],
        "corrections": data["corrections"],
    }


@app.post("/api/jobs/{job_id}/suggest-corrections")
async def suggest_corrections_endpoint(
    job_id: str, payload: dict, user: dict = Depends(current_user),
):
    """A partir de um comentário do revisor, a IA propõe correções globais.
    NÃO aplica nada — devolve sugestões com contagem de ocorrências para o
    usuário confirmar."""
    _load_job_meta(job_id, user["id"])
    data = _load_result_from_disk(job_id) or {}
    segments = data.get("segments") or []
    if not segments:
        raise HTTPException(409, "Job ainda sem segments processados")

    comment = (payload.get("comment") or "").strip()
    if not comment:
        raise HTTPException(400, "Comentário vazio")

    suggestions = await suggest_corrections(
        segments, comment, context=data.get("context"),
    )
    # anota quantas ocorrências cada sugestão realmente atinge no texto atual
    enriched = []
    for s in suggestions:
        count = _count_occurrences(segments, s["from"])
        if count == 0:
            continue
        enriched.append({**s, "count": count})
    return {"suggestions": enriched}


def _count_occurrences(segments: list[dict], frm: str) -> int:
    pattern = re.compile(rf"(?<!\w){re.escape(frm)}(?!\w)", re.IGNORECASE)
    return sum(len(pattern.findall(s.get("text") or "")) for s in segments)


# ---------- SSE de progresso ----------
@app.get("/api/jobs/{job_id}/events")
async def stream_events(job_id: str, request: Request, user: dict = Depends(current_user)):
    _load_job_meta(job_id, user["id"])
    job = store.get(job_id)
    if not job:
        raise HTTPException(404, "Job não está mais em memória")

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


# ---------- vídeo (com Range) ----------
@app.get("/api/jobs/{job_id}/video")
async def get_video(job_id: str, request: Request, user: dict = Depends(current_user)):
    _load_job_meta(job_id, user["id"])
    candidates = list((settings.DATA_DIR / job_id).glob("source.*"))
    if not candidates:
        raise HTTPException(404, "Arquivo não encontrado")
    return _range_response(candidates[0], request)


# ---------- helpers ----------
def _default_title(filename: str) -> str:
    return Path(filename).stem.replace("_", " ").replace("-", " ").strip()[:120]


def _job_to_dict(job, meta: dict) -> dict:
    # trim é persistido apenas no result.json — só lê do disco
    result = _load_result_from_disk(job.id)
    trim = (result or {}).get("trim")
    return {
        "id": job.id,
        "filename": job.filename,
        "title": meta.get("title") or job.filename,
        "status": job.status,
        "error": job.error,
        "duration": job.duration,
        "processing_seconds": meta.get("processing_seconds"),
        "segments": cap_uncertainty_flags(job.segments),
        "speakers": job.speakers,
        "trim": trim,
        "context": (result or {}).get("context", job.context if hasattr(job, "context") else ""),
        "expires_at": meta["expires_at"],
    }


def _load_job_meta(job_id: str, user_id: int) -> dict:
    """Retorna metadados do job se pertencer ao usuário; senão levanta 404/403."""
    with get_conn() as c:
        row = c.execute(
            "SELECT * FROM jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Job não encontrado")
    if row["user_id"] != user_id:
        raise HTTPException(403, "Sem acesso a este job")
    if row["expires_at"] <= int(time.time()):
        raise HTTPException(410, "Job expirado")
    return dict(row)


def _load_result_from_disk(job_id: str) -> dict | None:
    p = settings.DATA_DIR / job_id / "result.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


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

    return StreamingResponse(
        iter_file(),
        status_code=206,
        headers={
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
        },
        media_type=media_type,
    )


def _guess_media(ext: str) -> str:
    return {
        ".mp4": "video/mp4",
        ".mov": "video/quicktime",
        ".mkv": "video/x-matroska",
        ".webm": "video/webm",
    }.get(ext.lower(), "application/octet-stream")


# ---------- static (registrado por último) ----------
_NO_CACHE = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
}


@app.get("/")
async def index():
    return FileResponse(FRONT_DIR / "index.html", headers=_NO_CACHE)


class NoCacheStaticFiles(StaticFiles):
    """Mata o cache do navegador para os assets do frontend.
    Em dev, ver mudança no app.js/styles.css sem hard-refresh é essencial."""

    async def get_response(self, path: str, scope):
        resp = await super().get_response(path, scope)
        for k, v in _NO_CACHE.items():
            resp.headers[k] = v
        return resp


app.mount("/", NoCacheStaticFiles(directory=str(FRONT_DIR), html=False), name="static")
