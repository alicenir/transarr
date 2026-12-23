"""Health, status, dashboard stats, languages, tasks, logs, auth and the live WebSocket."""
from __future__ import annotations

import asyncio
import contextlib
import shutil
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import __version__, languages
from ..config import get_settings
from ..deps import Authed, Services, get_db, get_services, ws_authorised
from ..models import Episode, Movie, Service, Show, StatDaily, TranslationRequest
from ..services import auth, updates
from ..services import stats as stats_mod
from ..services.events import bus
from ..services.journal import Journal
from ..services.translator import ACTIVE, active_count

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health")
async def health():
    return {"status": "ok", "version": __version__}


# ============================================================================ auth (public)
class Credentials(BaseModel):
    username: str
    password: str


@router.get("/auth/state")
async def auth_state(request: Request, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    users = await auth.user_count(session)
    user = await auth.user_for_token(session, request.cookies.get(auth.SESSION_COOKIE))
    return {
        "auth_enabled": services.store["auth_enabled"],
        "has_users": users > 0,
        "user": user.username if user else None,
        "onboarding_done": services.store["onboarding_done"],
    }


@router.post("/auth/login")
async def login(body: Credentials, response: Response, session: AsyncSession = Depends(get_db)):
    token = await auth.login(session, body.username, body.password)
    if token is None:
        await asyncio.sleep(0.5)
        raise HTTPException(401, "wrong username or password")
    response.set_cookie(
        auth.SESSION_COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="lax", path="/"
    )
    return {"ok": True}


@router.post("/auth/logout")
async def logout(request: Request, response: Response, session: AsyncSession = Depends(get_db)):
    await auth.logout(session, request.cookies.get(auth.SESSION_COOKIE))
    response.delete_cookie(auth.SESSION_COOKIE, path="/")
    return {"ok": True}


@router.post("/auth/users")
async def create_user(
    body: Credentials, request: Request, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)
):
    """First user can be created by anyone (setup); later ones need an authenticated caller."""
    if await auth.user_count(session) > 0:
        from ..deps import require_auth

        await require_auth(request)
    try:
        u = await auth.create_user(session, body.username, body.password)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return {"ok": True, "username": u.username}


# ============================================================================ status / stats
@router.get("/status", dependencies=[Authed])
async def status(session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    s = get_settings()
    n_services = (await session.execute(select(func.count()).select_from(Service).where(Service.enabled.is_(True)))).scalar()
    return {
        "version": __version__,
        "update": updates.available(services.store),
        "ffprobe": shutil.which("ffprobe") is not None,
        "media_dir": str(s.media_dir),
        "media_dir_exists": s.media_dir.exists(),
        "radarr": services.store.radarr_configured(),
        "sonarr": services.store.sonarr_configured(),
        "bazarr": services.store.bazarr_configured(),
        "services": n_services,
        "active": await active_count(session),
        "paused": services.translator.paused,
        "open_failures": await Journal.open_failures(session),
        "target_languages": services.store["target_languages"],
        "onboarding_done": services.store["onboarding_done"],
        "budget": (await services.budget.current(session)).view() if services.budget and services.store["budget_enabled"] else None,
    }


@router.get("/stats", dependencies=[Authed])
async def stats(days: int = 30, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    since = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    daily = [
        {"date": r.date, "files": r.files, "lines": r.lines, "characters": r.characters, "cost_usd": round(r.cost_usd, 4)}
        for r in (await session.execute(select(StatDaily).where(StatDaily.date >= since).order_by(StatDaily.date))).scalars()
    ]
    totals = (
        await session.execute(
            select(func.coalesce(func.sum(StatDaily.files), 0), func.coalesce(func.sum(StatDaily.lines), 0),
                   func.coalesce(func.sum(StatDaily.cost_usd), 0.0))
        )
    ).one()
    by_status = dict(
        (await session.execute(select(TranslationRequest.status, func.count()).group_by(TranslationRequest.status))).all()
    )
    by_target = dict(
        (await session.execute(
            select(TranslationRequest.target_lang, func.count())
            .where(TranslationRequest.status.in_(("completed", "needs_review")))
            .group_by(TranslationRequest.target_lang)
        )).all()
    )
    counts = {
        "movies": (await session.execute(select(func.count()).select_from(Movie))).scalar(),
        "shows": (await session.execute(select(func.count()).select_from(Show))).scalar(),
        "episodes": (await session.execute(select(func.count()).select_from(Episode))).scalar(),
    }
    from .routes_library import library_gaps

    counts.update(await library_gaps(session, services))
    recent = (
        await session.execute(
            select(TranslationRequest).where(TranslationRequest.status.not_in(ACTIVE))
            .order_by(TranslationRequest.completed_at.desc().nulls_last()).limit(8)
        )
    ).scalars()
    from ..services.translator import request_summary

    return {
        "daily": daily,
        "totals": {"files": totals[0], "lines": totals[1], "cost_usd": round(float(totals[2]), 4)},
        "by_status": by_status,
        "by_target": by_target,
        "library": counts,
        "recent": [request_summary(r) for r in recent],
    }


@router.get("/dashboard", dependencies=[Authed])
async def dashboard(days: int = 30, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """The Stats page: library coverage now, and translation activity over the last ``days`` (0 = all time)."""
    return await stats_mod.dashboard(session, services.store, days)


@router.get("/languages")
async def language_catalog():
    return languages.catalog()


# ============================================================================ tasks
@router.get("/tasks", dependencies=[Authed])
async def list_tasks(services: Services = Depends(get_services)):
    return await services.tasks.describe()


@router.post("/tasks/{name}/run", dependencies=[Authed])
async def run_task(name: str, services: Services = Depends(get_services)):
    try:
        started = services.tasks.run_now(name)
    except KeyError as e:
        raise HTTPException(404, "unknown task") from e
    return {"started": started}


@router.post("/updates/check", dependencies=[Authed])
async def check_for_update(services: Services = Depends(get_services)):
    """Look for a new version now. Works too when the daily look is switched off."""
    try:
        return {"version": __version__, "update": await updates.check(services.sessionmaker, services.store, services.http)}
    except updates.CannotLook as e:
        raise HTTPException(502, f"{e}. Check that TransArr can reach the internet, then try again.") from e


# ============================================================================ live updates
@router.websocket("/ws")
async def ws(websocket: WebSocket):
    if not await ws_authorised(websocket):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    q = bus.subscribe()
    try:
        services: Services = websocket.app.state.services
        async with services.sessionmaker() as session:
            await websocket.send_json({"type": "active.count", "data": {"count": await active_count(session)}})
        while True:
            try:
                msg = await asyncio.wait_for(q.get(), timeout=25)
            except asyncio.TimeoutError:
                msg = {"type": "ping", "data": {}}
            await websocket.send_json(msg)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        bus.unsubscribe(q)
        with contextlib.suppress(Exception):
            await websocket.close()
