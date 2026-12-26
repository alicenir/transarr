"""Service container + FastAPI dependencies (kept apart from main.py to avoid import cycles)."""
from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import httpx
from fastapi import Depends, HTTPException, Request, WebSocket
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .config import added_folders, get_settings
from .services import auth
from .services.checkup import Checkup
from .services.retime import Retimer
from .services.arrivals import ArrivalWatch
from .services.advice import Advisor
from .services.blind import BlindTests
from .services.compare import Comparer
from .services.automation import Automation
from .services.budget import BudgetWatch
from .services.bulk import Bulk
from .services.files import Leftovers
from .services.folders import FolderService
from .services.library import LibraryService
from .services.notify import Notifier
from .services.router import AdapterRegistry
from .services.tasks import TaskRunner
from .services.translator import Translator
from .services.undo import Undo
from .services.updates import Updater
from .services.upgrade import UpgradeWatch
from .services.watchnow import WatchNow
from .settings_store import SettingsStore


@dataclass
class Services:
    sessionmaker: async_sessionmaker[AsyncSession]
    store: SettingsStore
    registry: AdapterRegistry
    library: LibraryService
    translator: Translator
    automation: Automation
    tasks: TaskRunner
    bulk: Bulk
    leftovers: Leftovers
    http: httpx.AsyncClient | None = None
    notifier: Notifier | None = None
    budget: BudgetWatch | None = None
    upgrades: UpgradeWatch | None = None
    arrivals: ArrivalWatch | None = None
    comparer: Comparer | None = None
    undo: Undo | None = None
    checkup: Checkup | None = None
    updater: Updater | None = None
    retimer: Retimer | None = None
    advisor: Advisor | None = None
    blind: BlindTests | None = None
    watch: WatchNow | None = None
    folders: FolderService | None = None


def get_services(request: Request) -> Services:
    return request.app.state.services


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.services.sessionmaker() as session:
        yield session


# ---------------------------------------------------------------------------- auth
def _provided_key(headers, query) -> str | None:  # noqa: ANN001
    return headers.get("x-api-key") or query.get("apikey") or query.get("api_key")


async def _authorised(services: Services, headers, query, cookies) -> bool:  # noqa: ANN001
    if not services.store["auth_enabled"]:
        return True
    if auth.api_key_ok(_provided_key(headers, query), services.store["api_key"]):
        return True
    async with services.sessionmaker() as session:
        return await auth.user_for_token(session, cookies.get(auth.SESSION_COOKIE)) is not None


async def require_auth(request: Request) -> None:
    services = get_services(request)
    if not await _authorised(services, request.headers, request.query_params, request.cookies):
        raise HTTPException(401, "authentication required")


async def require_api_key_or_auth(request: Request) -> None:
    """Webhooks: always need the API key once auth is on; also accepted while auth is off if sent."""
    await require_auth(request)


async def ws_authorised(ws: WebSocket) -> bool:
    services: Services = ws.app.state.services
    return await _authorised(services, ws.headers, ws.query_params, ws.cookies)


Authed = Depends(require_auth)


# ---------------------------------------------------------------------------- paths
def allowed_roots() -> list[Path]:
    s = get_settings()
    return [s.media_dir.resolve(), (s.config_dir / "uploads").resolve(), *(p.resolve() for p in added_folders)]


def ensure_path_allowed(path: str) -> Path:
    """Only files under the media folder, a folder a person added, or /config/uploads may be read or written via the API."""
    from .connectors.probe import split_embedded_ref

    video, _ = split_embedded_ref(path)
    p = Path(video).resolve()
    for root in allowed_roots():
        if p == root or root in p.parents:
            return p
    raise HTTPException(403, "path is outside the media folder")
