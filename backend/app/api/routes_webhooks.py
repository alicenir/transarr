"""Radarr / Sonarr / Bazarr webhooks.

Configure in Radarr/Sonarr: Settings -> Connect -> Webhook, URL
  http://ivritsub:8787/api/webhooks/radarr?instance_id=<id>[&token=<IVRISUB_WEBHOOK_TOKEN>]
Events: On Import / On Upgrade (Test is answered immediately).
Bazarr (custom post-processing, e.g. curl) may POST {"radarr_id": N} or
{"sonarr_episode_id": N} to /api/webhooks/bazarr.
Re-evaluation runs in the background so the *arr never times out.
"""
from __future__ import annotations

import hmac
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_session
from ..deps import Services, get_services
from ..models import ArrInstance

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])

# Radarr: Download (import/upgrade), MovieAdded, Rename. Sonarr: Download, SeriesAdd, Rename.
REEVALUATE_EVENTS = {"download", "movieadded", "rename", "seriesadd"}


def _check_token(token: str | None) -> None:
    expected = get_settings().webhook_token
    if expected and not hmac.compare_digest(token or "", expected):
        raise HTTPException(401, "bad webhook token")


async def _instances(session: AsyncSession, kind: str, instance_id: int | None) -> list[int]:
    stmt = select(ArrInstance.id).where(ArrInstance.kind == kind, ArrInstance.enabled.is_(True))
    if instance_id:
        stmt = stmt.where(ArrInstance.id == instance_id)
    return list((await session.execute(stmt)).scalars())


async def _reevaluate(svc: Services, instance_ids: list[int], item_ids: set[int]) -> None:
    for iid in instance_ids:
        try:
            await svc.eligibility.sync_instance(iid, trigger="webhook", only_item_ids=item_ids)
        except Exception:  # noqa: BLE001
            log.exception("webhook re-evaluation failed for instance %s", iid)


async def _payload(request: Request) -> dict:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


@router.post("/radarr", status_code=202)
async def radarr_hook(
    request: Request, bg: BackgroundTasks, instance_id: int | None = None, token: str | None = Query(None),
    session: AsyncSession = Depends(get_session), svc: Services = Depends(get_services),
):
    _check_token(token)
    data = await _payload(request)
    event = str(data.get("eventType", "")).lower()
    if event == "test":
        return {"ok": True, "event": "Test"}
    movie_id = (data.get("movie") or {}).get("id")
    if movie_id is None or (event and event not in REEVALUATE_EVENTS):
        return {"ok": True, "ignored": event or "unknown"}
    ids = await _instances(session, "radarr", instance_id)
    bg.add_task(_reevaluate, svc, ids, {int(movie_id)})
    return {"ok": True, "queued_reevaluation": {"instances": ids, "movie_id": movie_id}}


@router.post("/sonarr", status_code=202)
async def sonarr_hook(
    request: Request, bg: BackgroundTasks, instance_id: int | None = None, token: str | None = Query(None),
    session: AsyncSession = Depends(get_session), svc: Services = Depends(get_services),
):
    _check_token(token)
    data = await _payload(request)
    event = str(data.get("eventType", "")).lower()
    if event == "test":
        return {"ok": True, "event": "Test"}
    ep_ids = {int(e["id"]) for e in data.get("episodes") or [] if e.get("id") is not None}
    if not ep_ids or (event and event not in REEVALUATE_EVENTS):
        return {"ok": True, "ignored": event or "unknown"}
    ids = await _instances(session, "sonarr", instance_id)
    bg.add_task(_reevaluate, svc, ids, ep_ids)
    return {"ok": True, "queued_reevaluation": {"instances": ids, "episode_ids": sorted(ep_ids)}}


@router.post("/bazarr", status_code=202)
async def bazarr_hook(
    request: Request, bg: BackgroundTasks, token: str | None = Query(None),
    session: AsyncSession = Depends(get_session), svc: Services = Depends(get_services),
):
    _check_token(token)
    data = await _payload(request)
    data.update({k: v for k, v in request.query_params.items() if k != "token"})
    if str(data.get("eventType", "")).lower() == "test":
        return {"ok": True, "event": "Test"}
    if data.get("radarr_id"):
        ids = await _instances(session, "radarr", None)
        bg.add_task(_reevaluate, svc, ids, {int(data["radarr_id"])})
        return {"ok": True, "queued_reevaluation": {"instances": ids, "movie_id": int(data["radarr_id"])}}
    if data.get("sonarr_episode_id"):
        ids = await _instances(session, "sonarr", None)
        bg.add_task(_reevaluate, svc, ids, {int(data["sonarr_episode_id"])})
        return {"ok": True, "queued_reevaluation": {"instances": ids, "episode_id": int(data["sonarr_episode_id"])}}
    return {"ok": True, "ignored": "no radarr_id / sonarr_episode_id"}
