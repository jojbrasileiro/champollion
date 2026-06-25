"""Varredura periódica: apaga dados de jobs e sessões expirados."""
import asyncio
import shutil
import time

from .db import get_conn
from .settings import settings

SWEEP_INTERVAL_SECONDS = 600  # 10 min


async def cleanup_loop() -> None:
    while True:
        try:
            await asyncio.sleep(SWEEP_INTERVAL_SECONDS)
            await sweep()
        except asyncio.CancelledError:
            return
        except Exception as exc:
            print(f"[cleanup] erro inesperado: {exc}")


async def sweep() -> None:
    now = int(time.time())
    removed_jobs = 0
    with get_conn() as c:
        expired = c.execute(
            "SELECT id FROM jobs WHERE expires_at <= ?",
            (now,),
        ).fetchall()
        for row in expired:
            job_dir = settings.DATA_DIR / row["id"]
            if job_dir.exists():
                shutil.rmtree(job_dir, ignore_errors=True)
            c.execute("DELETE FROM jobs WHERE id = ?", (row["id"],))
            removed_jobs += 1
        c.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
    if removed_jobs:
        print(f"[cleanup] removidos {removed_jobs} jobs expirados")
