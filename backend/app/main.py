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
    routes_folders,
    routes_glossary,
    routes_library,
    routes_log,
    routes_models,
    routes_notify,
    routes_backup,
    routes_queue,
    routes_requests,
    routes_screens,
    routes_services,
    routes_settings,
    routes_story,
    routes_system,
    routes_watch,
    routes_webhooks,
)
from .config import get_fernet, get_settings, setup_logging
from .db import dispose_db, get_engine, init_db, session_factory
from .deps import Services
from .models import TranslationRequest
from .services.checkup import Checkup
from .services.retime import Retimer
from .services.automation import Automation
from .services import forgot
from .services import stats as stats_mod
from .services.bulk import Bulk
from .services.events import log_buffer
from .services.artwork import Artwork
from .services.files import Leftovers
from .services.folders import FolderService
from .services import journal as journal_mod
from .services.journal import Problem
from .services.library import LibraryService, plural
from .services import backup, updates
from .services.budget import BudgetWatch
from .services.notify import Notifier
from .services.router import AdapterRegistry
from .services.tasks import TaskDef, TaskFailed, TaskRunner, cleanup
from .services.translator import Translator
from .services.undo import Undo
from .services.upgrade import UpgradeWatch
from .services.arrivals import ArrivalWatch
from .services.advice import Advisor
from .services.blind import BlindTests
from .services.compare import Comparer
from .services.listen import Listener
from .services.watching import WatchingNext
from .services.watchnow import WatchNow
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

    notifier = Notifier(sm, store, http)

    async def announce(req: TranslationRequest) -> None:
        notifier.translated(req)

    budget = BudgetWatch(sm, store)

    async def spend_check(req: TranslationRequest) -> None:
        await budget.after_spend(req)

    translator = Translator(sm, store, registry, post_write=[after_write, announce, spend_check])
    budget.pause, budget.resume = translator.pause, translator.resume
    budget.is_paused = lambda: translator.paused
    budget.warn = notifier.budget_near
    translator.after_batch.append(notifier.batch_ended)
    journal_mod.on_failure(notifier.problem)
    automation = Automation(sm, store, translator)
    upgrades = UpgradeWatch(sm, store, translator)
    library.on_upgrade.append(upgrades.upgraded)
    arrivals = ArrivalWatch(sm, store, translator)
    library.on_scanned.append(arrivals.detect)
    library.after_sync.append(arrivals.handle_new)
    comparer = Comparer(sm, store, registry, budget.allows)
    automation.first = WatchingNext(sm, store, http).pick
    listener = Listener(sm, store, http)
    translator.listener = automation.listener = listener
    automation.allowed = budget.allows
    tasks = TaskRunner(sm, store)

    leftovers = Leftovers(sm)

    async def sync(kind: str) -> str:
        app_name = "Radarr" if kind == "movies" else "Sonarr"
        summary = await (library.sync_movies() if kind == "movies" else library.sync_shows())
        if summary.errors:
            raise TaskFailed(Problem(
                f"{app_name} did not answer", "Check that it is running and that its address and key in Settings are right.",
                "connections", kind, "\n".join(summary.errors),
            ))
        await store.update({f"{kind}_held": summary.held_titles + ([""] * (summary.held - len(summary.held_titles)))})
        if summary.held:
            await library.journal.fail(Problem(
                f"{plural(summary.held, 'title')} vanished from {app_name} at once",
                "Nothing was removed here. If you really deleted them, confirm it in Tasks.", "task", f"{kind}_sync",
                ", ".join(summary.held_titles), f"held:{kind}",
            ), "tasks")
        else:
            await library.journal.resolve(f"held:{kind}")
            if store["leftovers_mode"] == "delete":
                await leftovers.remove()
        return summary.message()

    folders = FolderService(library, Artwork(sm, store, http))

    async def folders_run() -> str:
        found = await folders.look()
        await store.update({"folders_held": found.held_titles + [""] * (found.held - len(found.held_titles))})
        if found.held:
            await library.journal.fail(Problem(
                f"{plural(found.held, 'title')} vanished from your folders at once",
                "Nothing was removed here. If you really deleted them, confirm it in Tasks.", "task", "folders_sync",
                ", ".join(found.held_titles), "held:folders",
            ), "tasks")
        else:
            await library.journal.resolve("held:folders")
            if store["leftovers_mode"] == "delete" and found.removed:
                await leftovers.remove()
        if found.errors:
            where, why = found.errors[0]
            raise TaskFailed(Problem(
                f"{where} can't be read", f"{why} Check that the disk or the NAS is on, and that TransArr's container still has this folder. Its titles stay in the library.",
                "connections", "folders", "\n".join(f"{p}: {w}" for p, w in found.errors),
            ))
        return found.message()

    async def automation_run() -> str:
        return (await automation.run()).message()

    async def cleanup_run() -> str:
        resumed = await budget.new_month()
        done = await cleanup(sm, int(store["undo_days"]))
        return f"{done}; {resumed}" if resumed else done

    tasks.register(TaskDef("movies_sync", "Sync movies", lambda: sync("movies"), schedule_key="movies_schedule",
                           enabled=store.radarr_configured, at_first_start=True))
    tasks.register(TaskDef("shows_sync", "Sync TV shows", lambda: sync("shows"), schedule_key="shows_schedule",
                           enabled=store.sonarr_configured, at_first_start=True))
    tasks.register(TaskDef("folders_sync", "Look in your folders", folders_run, schedule_key="folders_schedule", enabled=lambda: folders.active))
    folders.on_change, folders.start = tasks.reschedule, lambda: tasks.run_now("folders_sync")
    await folders.load()
    tasks.register(TaskDef("automation", "Translate what is missing", automation_run, schedule_key="automation_schedule",
                           enabled=lambda: bool(store["automation_enabled"])))
    tasks.register(TaskDef("cleanup", "Clear old history", cleanup_run, fixed_schedule="30 4 * * *", quiet=True))
    async def rewrite_run() -> str:
        written, kept = await translator.rewrite_all()
        if not written and not kept:
            return "nothing to save yet"
        left = f", {plural(kept, 'file')} changed by someone else left alone" if kept else ""
        return f"{plural(written, 'subtitle')} saved with the current layout{left}"

    tasks.register(TaskDef("rewrite", "Save finished subtitles again", rewrite_run))

    async def backup_run() -> str:
        info = await backup.make(get_engine(), get_settings(), "scheduled")
        gone = backup.prune(get_settings(), int(store["backup_keep"]))
        return f"saved {info.name} ({info.size / 1_048_576:.1f} MB)" + (f", removed {plural(gone, 'older one')}" if gone else "")

    tasks.register(TaskDef("backup", "Back up settings and history", backup_run, schedule_key="backup_schedule",
                           enabled=lambda: bool(store["backup_enabled"]), quiet=True))
    checkup = Checkup(sm, store, translator, library.notify_written)
    tasks.register(TaskDef("checkup", "Check the subtitles you have", checkup.run, fixed_schedule="30 5 * * *",
                           enabled=lambda: bool(store["checkup_enabled"]), quiet=True))

    async def before_update() -> None:
        await backup.make(get_engine(), get_settings(), "before-update")
        backup.prune(get_settings(), updates.Updater.KEEP, "before-update")

    updater = updates.Updater(sm, store, before_update, http)
    tasks.register(TaskDef("updates", "Look for a new version", updater.look, every=updates.LOOK_EVERY,
                           enabled=lambda: bool(store["update_check"]), quiet=True))
    store.on_change(tasks.on_settings_change)
    bulk = Bulk(sm, store, automation, translator)
    watch = WatchNow(sm, store, automation, translator, library.tell_media_servers, http, library.look)
    watch.message, watch.held = notifier.watch_ready, notifier.watch_held
    translator.on_saved, translator.on_dropped = watch.saved, after_write
    return Services(sm, store, registry, library, translator, automation, tasks, bulk, leftovers, http, notifier, budget, upgrades, arrivals, comparer, Undo(sm, store),
                    checkup, updater, Retimer(sm, store, translator, library.notify_written), Advisor(sm, store, bulk), BlindTests(sm, comparer), watch, folders)


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    setup_logging(s.log_level)
    logging.getLogger().addHandler(log_buffer)
    s.config_dir.mkdir(parents=True, exist_ok=True)
    get_fernet()  # create /config/.secret_key on first boot
    if backup.apply_staged(s):
        log.info("Started from the restored backup")
    await init_db()
    forgot.tidy()  # codes from before a restart don't work anymore
    svc = await build_services()
    async with svc.sessionmaker() as session:
        await stats_mod.backfill(session)
    app.state.services = svc
    recovered = await svc.translator.recover()
    svc.translator.start()
    svc.tasks.start()
    svc.watch.begin()
    await svc.updater.settle()
    if not svc.store["onboarding_done"]:
        await svc.store.update({"notes_seen": __version__})  # a new install: nothing is new yet
    log.info("TransArr %s ready on :%d (resumed %d request(s))", __version__, s.port, recovered)
    try:
        yield
    finally:
        await svc.watch.stop()
        await svc.tasks.stop()
        await svc.upgrades.stop()
        await svc.updater.stop()
        await svc.retimer.stop()
        await svc.translator.stop()
        await svc.notifier.aclose()
        await svc.registry.aclose()
        await dispose_db()


def create_app() -> FastAPI:
    app = FastAPI(title="TransArr", version=__version__, lifespan=lifespan)
    for r in (routes_system, routes_settings, routes_services, routes_models, routes_watch, routes_library, routes_folders, routes_requests, routes_glossary,
              routes_queue, routes_story, routes_log, routes_screens, routes_webhooks, routes_notify, routes_backup):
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
