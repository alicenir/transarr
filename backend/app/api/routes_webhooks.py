"""Radarr / Sonarr webhooks: re-sync the item, then apply the same rules as scheduled automation.

With automatic translation off, only the library is brought up to date: a download never starts a paid
translation by itself. If the item's delay has not elapsed yet it is simply left for the scheduled run.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select

from ..deps import Services, get_services, require_auth
from ..models import Episode, Movie, Show

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/webhooks", tags=["webhooks"], dependencies=[Depends(require_auth)])

OFF = "automatic translation is off"
HANDLED = {"Download", "MovieFileImported", "EpisodeFileImported", "Rename"}


async def _json(request: Request) -> dict:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


@router.post("/radarr")
async def radarr_hook(request: Request, services: Services = Depends(get_services)):
    data = await _json(request)
    event = data.get("eventType", "")
    if event == "Test":
        return {"ok": True, "message": "TransArr received the test"}
    if event not in HANDLED:
        return {"ok": True, "ignored": event}
    radarr_id = (data.get("movie") or {}).get("id")
    if not radarr_id:
        return {"ok": False, "error": "no movie id"}
    summary = await services.library.sync_movies(only_radarr_id=int(radarr_id))
    if summary.errors:
        return {"ok": False, "error": "; ".join(summary.errors)}
    async with services.sessionmaker() as session:
        m = (await session.execute(select(Movie).where(Movie.radarr_id == int(radarr_id)))).scalar_one_or_none()
    if m is None:
        return {"ok": True, "queued": 0, "reason": "no file yet"}
    if not services.store["automation_enabled"]:
        return {"ok": True, "queued": 0, "reason": OFF}
    d = await services.automation.queue_movie(m.id, "webhook")
    log.info("radarr webhook %s for %s: queued %d (%s)", event, m.title, len(d.specs), d.reason or "ok")
    return {"ok": True, "queued": len(d.specs), "reason": d.reason}


@router.post("/sonarr")
async def sonarr_hook(request: Request, services: Services = Depends(get_services)):
    data = await _json(request)
    event = data.get("eventType", "")
    if event == "Test":
        return {"ok": True, "message": "TransArr received the test"}
    if event not in HANDLED:
        return {"ok": True, "ignored": event}
    series_id = (data.get("series") or {}).get("id")
    episode_ids = [int(e["id"]) for e in data.get("episodes") or [] if e.get("id")]
    if not series_id:
        return {"ok": False, "error": "no series id"}
    summary = await services.library.sync_shows(only_sonarr_id=int(series_id))
    if summary.errors:
        return {"ok": False, "error": "; ".join(summary.errors)}
    if not services.store["automation_enabled"]:
        return {"ok": True, "queued": 0, "reasons": [OFF]}
    queued, reasons = 0, []
    async with services.sessionmaker() as session:
        show = (await session.execute(select(Show).where(Show.sonarr_id == int(series_id)))).scalar_one_or_none()
        q = select(Episode.id).where(Episode.sonarr_id.in_(episode_ids)) if episode_ids else select(Episode.id).where(False)
        ids = [r[0] for r in await session.execute(q)]
    for eid in ids:
        d = await services.automation.queue_episode(eid, "webhook")
        queued += len(d.specs)
        if d.reason:
            reasons.append(d.reason)
    log.info("sonarr webhook %s for %s: queued %d", event, show.title if show else series_id, queued)
    return {"ok": True, "queued": queued, "reasons": sorted(set(reasons))}
