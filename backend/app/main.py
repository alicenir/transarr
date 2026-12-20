"""TransArr FastAPI application: API + static React UI on :8787."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from . import __version__
from .api import (
    routes_glossary,
    routes_library,
    routes_requests,
    routes_services,
    routes_settings,
    routes_system,
    routes_webhooks,
)
from .config import get_fernet, get_settings, setup_logging
from .db import dispose_db, init_db, session_factory
from .deps import Services
from .models import TranslationRequest
from .services.automation import Automation
from .services.events import log_buffer
from .services.library import LibraryService
from .services.router import AdapterRegistry
from .services.tasks import TaskDef, TaskRunner, cleanup
from .services.translator import Translator
from .settings_store import SettingsStore

log = logging.getLogger("transarr")


async def build_services(
    sessionmaker: async_sessionmaker[AsyncSession] | None = None, http: httpx.AsyncClient | None = None
) -> Services:
    sm = sessionmaker or session_factory()
    store = SettingsStore(sm)
    await store.load()
    registry = AdapterRegistry(client=http)
    library = LibraryService(sm, store, http=http)

    async def after_write(req: TranslationRequest) -> None:
        if req.movie_id or req.episode_id:
            await library.notify_written(req.movie_id, req.episode_id)

    translator = Translator(sm, store, registry, post_write=[after_write])
    automation = Automation(sm, store, translator)
    tasks = TaskRunner(sm, store)

    async def library_sync() -> str:
        parts = []
        for fn in (library.sync_movies, library.sync_shows):
            summary = await fn()
            parts.append("; ".join(summary.errors) if summary.errors else summary.message())
        return " · ".join(p for p in parts if p)

    async def automation_run() -> str:
        return (await automation.run()).message()

    async def cleanup_run() -> str:
        return await cleanup(sm)

    tasks.register(TaskDef("library_sync", "Sync library from Radarr / Sonarr", library_sync, schedule_key="sync_schedule",
                           enabled=lambda: store.radarr_configured() or store.sonarr_configured()))
    tasks.register(TaskDef("automation", "Translate missing subtitles", automation_run, schedule_key="automation_schedule",
                           enabled=lambda: bool(store["automation_enabled"])))
    tasks.register(TaskDef("cleanup", "Clean up old history", cleanup_run, fixed_schedule="30 4 * * *"))
    store.on_change(tasks.on_settings_change)
    return Services(sm, store, registry, library, translator, automation, tasks, http)


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    setup_logging(s.log_level)
    logging.getLogger().addHandler(log_buffer)
    s.config_dir.mkdir(parents=True, exist_ok=True)
    get_fernet()  # create /config/.secret_key on first boot
    await init_db()
    svc = await build_services()
    app.state.services = svc
    recovered = await svc.translator.recover()
    svc.translator.start()
    svc.tasks.start()
    log.info("TransArr %s ready on :%d (resumed %d request(s))", __version__, s.port, recovered)
    try:
        yield
    finally:
        await svc.tasks.stop()
        await svc.translator.stop()
        await svc.registry.aclose()
        await dispose_db()


def create_app() -> FastAPI:
    app = FastAPI(title="TransArr", version=__version__, lifespan=lifespan)
    for r in (routes_system, routes_settings, routes_services, routes_library, routes_requests, routes_glossary, routes_webhooks):
        app.include_router(r.router)

    static = get_settings().static_dir
    if (static / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(404)
        candidate = (static / full_path).resolve()
        if full_path and candidate.is_file() and static.resolve() in candidate.parents:
            return FileResponse(candidate)
        index = static / "index.html"
        if index.is_file():
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
        return {"name": "TransArr", "ui": "not built", "api": "/docs"}

    return app


app = create_app()
