"""Service container + FastAPI dependencies (kept apart from main.py to avoid import cycles)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import httpx
from fastapi import HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .services.eligibility import EligibilityService
from .services.glossary import find_by_external_id
from .services.router import AdapterRegistry
from .services.scheduler import SyncScheduler
from .services.watcher import FolderWatcher
from .services.worker import JobQueue, TranslationPipeline, create_job


@dataclass
class Services:
    registry: AdapterRegistry
    pipeline: TranslationPipeline
    queue: JobQueue
    eligibility: EligibilityService
    scheduler: SyncScheduler
    watcher: FolderWatcher | None
    http: httpx.AsyncClient | None = None


def get_services(request: Request) -> Services:
    return request.app.state.services


def allowed_roots() -> list[Path]:
    s = get_settings()
    roots = [s.media_dir, s.config_dir / "uploads", *s.watch_path_list]
    return [r.resolve() for r in roots]


def ensure_path_allowed(path: str) -> Path:
    """Only files under /media, watch paths or /config/uploads may be read or written via the API."""
    from .connectors.probe import split_embedded_ref

    video, _ = split_embedded_ref(path)
    p = Path(video).resolve()
    for root in allowed_roots():
        if p == root or root in p.parents:
            return p
    raise HTTPException(403, f"path outside allowed roots ({', '.join(str(r) for r in allowed_roots())})")


def make_enqueue(queue: JobQueue):  # noqa: ANN201
    """create_and_enqueue callback used by eligibility sync and the folder watcher."""

    async def create_and_enqueue(session: AsyncSession, source: str, external_id: str | None, video_path: str | None = None):
        g = await find_by_external_id(session, external_id)
        output = None
        if video_path:
            from .services.parser import derive_output_path

            output = str(derive_output_path(source, get_settings().default_profile, video_path))
        job, created = await create_job(session, source, glossary_id=g.id if g else None, output_path=output)
        if created:
            await queue.enqueue(job.id)
        return job.id

    return create_and_enqueue
