import asyncio
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class Job:
    id: str
    filename: str
    source_path: Path
    audio_path: Optional[Path] = None
    duration: float = 0.0
    status: str = "queued"  # queued | processing | done | error
    error: Optional[str] = None
    segments: list = field(default_factory=list)
    speakers: list = field(default_factory=list)
    events: list = field(default_factory=list)
    _new_event: asyncio.Event = field(default_factory=asyncio.Event)

    def emit(self, kind: str, payload: dict | None = None) -> None:
        evt = {"kind": kind, **(payload or {})}
        self.events.append(evt)
        self._new_event.set()

    async def wait_for_event(self) -> None:
        await self._new_event.wait()
        self._new_event.clear()


class JobStore:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}

    def create(self, filename: str, source_path: Path) -> Job:
        job_id = uuid.uuid4().hex[:12]
        job = Job(id=job_id, filename=filename, source_path=source_path)
        self._jobs[job_id] = job
        return job

    def get(self, job_id: str) -> Optional[Job]:
        return self._jobs.get(job_id)


store = JobStore()
