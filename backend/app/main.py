"""IvritSub FastAPI application: API + static React UI on :8787."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from . import __version__
from .api import routes_arr, routes_glossaries, routes_jobs, routes_providers, routes_webhooks
from .config import get_settings, get_fernet, setup_logging
from .connectors.probe import ffprobe_available
from .db import dispose_db, get_engine, init_db, session_factory
from .deps import Services, get_services, make_enqueue
from .schemas import HealthOut
from .services.eligibility import EligibilityService
from .services.router import AdapterRegistry
from .services.scheduler import SyncScheduler
from .services.watcher import FolderWatcher
from .services.worker import JobQueue, TranslationPipeline

log = logging.getLogger("ivritsub")


def build_services(start_background: bool = True) -> Services:
    s = get_settings()
    sm = session_factory()
    registry = AdapterRegistry()
    hooks: list = []
    pipeline = TranslationPipeline(sm, registry, hooks)
    queue = JobQueue(pipeline, s.worker_concurrency)
    enqueue = make_enqueue(queue)
    eligibility = EligibilityService(sm, enqueue)
    hooks.append(eligibility.post_write_scan)  # Bazarr disk scan after each write
    scheduler = SyncScheduler(sm, eligibility)
    watcher = None
    if s.watch_path_list:

        async def watch_enqueue(video: Path) -> bool:
            from .services.parser import pick_source_sidecar

            src = pick_source_sidecar(video)
            if src is None:
                return False
            async with sm() as session:
                await enqueue(session, str(src), None, str(video))
            return True

        watcher = FolderWatcher(s.watch_path_list, s.watch_interval_seconds, watch_enqueue)
    return Services(registry, pipeline, queue, eligibility, scheduler, watcher)


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    setup_logging(s.log_level)
    s.config_dir.mkdir(parents=True, exist_ok=True)
    get_fernet()  # create /config/.secret_key on first boot
    await init_db()
    svc = build_services()
    app.state.services = svc
    recovered = await svc.queue.recover()
    svc.queue.start()
    svc.scheduler.start()
    if svc.watcher:
        svc.watcher.start()
    log.info("IvritSub %s ready on :%d (recovered %d job(s))", __version__, s.port, recovered)
    try:
        yield
    finally:
        if svc.watcher:
            await svc.watcher.stop()
        await svc.scheduler.stop()
        await svc.queue.stop()
        await svc.registry.aclose()
        await dispose_db()


app = FastAPI(title="IvritSub", version=__version__, lifespan=lifespan)
for r in (routes_providers, routes_glossaries, routes_arr, routes_jobs, routes_webhooks):
    app.include_router(r.router)


@app.get("/api/health", response_model=HealthOut)
async def health(svc: Services = Depends(get_services)):
    db_state, mode = "ok", "unknown"
    try:
        async with get_engine().connect() as conn:
            mode = (await conn.execute(text("PRAGMA journal_mode"))).scalar() or "unknown"
    except Exception as e:  # noqa: BLE001
        db_state = f"error: {type(e).__name__}"
    return HealthOut(
        status="ok" if db_state == "ok" else "degraded",
        version=__version__,
        db=db_state,
        journal_mode=mode,
        ffprobe=ffprobe_available(),
        workers=svc.queue.concurrency,
        queue_depth=svc.queue.depth,
    )


# ------------------------------------------------------------------ SPA
_static = get_settings().static_dir
if (_static / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=_static / "assets"), name="assets")


@app.get("/{full_path:path}", include_in_schema=False)
async def spa(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(404)
    candidate = (_static / full_path).resolve()
    if full_path and candidate.is_file() and _static.resolve() in candidate.parents:
        return FileResponse(candidate)
    index = _static / "index.html"
    if index.is_file():
        return FileResponse(index)
    return {"name": "IvritSub", "ui": "not built", "api": "/docs"}
