"""Bulk translation and the queue: estimate, start, pause, continue, cancel, and what is going on now."""
from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import Authed, Services, get_db, get_services
from ..models import Batch, Episode, Movie, Show, TranslationRequest
from ..services.bulk import TYPICAL_LINES, Scope
from ..services.events import bus
from ..services.translator import ACTIVE, request_summary

router = APIRouter(prefix="/api", tags=["queue"], dependencies=[Authed])


class ScopeIn(BaseModel):
    movies: list[int] = Field(default_factory=list, max_length=20000)
    shows: list[int] = Field(default_factory=list, max_length=5000)
    seasons: list[int] = Field(default_factory=list, max_length=5000)
    episodes: list[int] = Field(default_factory=list, max_length=20000)
    all_missing: bool = False
    exclude: list[str] = Field(default_factory=list, max_length=5000)

    def scope(self) -> Scope:
        return Scope(self.movies, self.shows, self.seasons, self.episodes, self.all_missing, self.exclude)


class StartIn(ScopeIn):
    context_level: Literal["quick", "scene", "full"] = "scene"
    order: Literal["newest", "shortest", "oldest"] = "newest"
    cap_usd: float | None = Field(None, gt=0, le=100000)
    trial: bool = False


class ResumeIn(BaseModel):
    cap_usd: float | None = Field(None, gt=0, le=100000)
    no_cap: bool = False


@router.post("/bulk/estimate")
async def estimate(body: ScopeIn, services: Services = Depends(get_services)):
    return await services.bulk.estimate(body.scope())


@router.post("/bulk/start")
async def start(body: StartIn, services: Services = Depends(get_services)):
    batch = await services.bulk.start(body.scope(), body.context_level, body.order, body.cap_usd, body.trial)
    if batch is None:
        raise HTTPException(409, "Nothing here needs a translation right now.")
    return {"id": batch.id, "total": batch.total}


async def _batch_view(session: AsyncSession, b: Batch, services: Services) -> dict:
    rows = (
        await session.execute(
            select(TranslationRequest.status, func.count(), func.sum(TranslationRequest.cost_usd))
            .where(TranslationRequest.batch_id == b.id).group_by(TranslationRequest.status)
        )
    ).all()
    counts = {st: n for st, n, _ in rows}
    return {
        "id": b.id, "title": b.title, "status": b.status, "paused_reason": b.paused_reason, "context_level": b.context_level,
        "cap_usd": b.cap_usd, "spent_usd": round(sum(float(c or 0) for _, _, c in rows), 4), "trial": b.pause_after is not None,
        "total": sum(counts.values()), "failed": counts.get("failed", 0),
        "done": sum(n for st, n in counts.items() if st not in ACTIVE), "created_at": b.created_at.isoformat(),
    }


async def _posters(session: AsyncSession, reqs: list[TranslationRequest]) -> dict[int, dict]:
    movies = {r.movie_id for r in reqs if r.movie_id}
    episodes = {r.episode_id for r in reqs if r.episode_id}
    mp = dict((await session.execute(select(Movie.id, Movie.poster_url).where(Movie.id.in_(movies)))).all())
    ep = {
        eid: (sid, url) for eid, sid, url in await session.execute(
            select(Episode.id, Show.id, Show.poster_url).join(Show, Show.id == Episode.show_id).where(Episode.id.in_(episodes))
        )
    }
    return {
        r.id: {
            "poster_url": mp.get(r.movie_id) if r.movie_id else ep.get(r.episode_id, (None, None))[1],
            "show_id": ep.get(r.episode_id, (None, None))[0] if r.episode_id else None,
        }
        for r in reqs
    }


def _guess(r: TranslationRequest) -> int:
    return json.loads(r.options_json or "{}").get("est_lines") or TYPICAL_LINES.get(r.media_type, 900)


@router.get("/queue")
async def queue(session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """Everything the Queue screen shows: batches, running, up next, just finished."""
    tr = services.translator
    batches = list(
        (await session.execute(select(Batch).where(Batch.status.in_(("running", "paused"))).order_by(Batch.id))).scalars()
    )
    if not batches:  # the last one stays visible until something new starts
        batches = list((await session.execute(select(Batch).order_by(Batch.id.desc()).limit(1))).scalars())
    active = list(
        (
            await session.execute(
                select(TranslationRequest).where(TranslationRequest.status.in_(ACTIVE)).order_by(
                    TranslationRequest.batch_id.is_not(None), TranslationRequest.batch_id,
                    TranslationRequest.queue_order, TranslationRequest.id,
                )
            )
        ).scalars()
    )
    running = [r for r in active if tr.is_running(r.id)]
    waiting = [r for r in active if not tr.is_running(r.id)]
    finished = list(
        (
            await session.execute(
                select(TranslationRequest).where(TranslationRequest.status.not_in(ACTIVE))
                .order_by(TranslationRequest.completed_at.desc().nulls_last(), TranslationRequest.id.desc()).limit(30)
            )
        ).scalars()
    )
    to_check = (
        await session.execute(
            select(func.count(), func.coalesce(func.sum(TranslationRequest.flagged_lines), 0), func.min(TranslationRequest.id))
            .where(TranslationRequest.status == "needs_review")
        )
    ).one()
    left = 0.0
    for level in {r.context_level for r in active}:
        group = [r for r in active if r.context_level == level]
        lines = sum((r.total_lines or _guess(r)) - (r.done_lines or 0) for r in group)
        left += (await services.bulk.price(session, lines, len(group), level))["seconds"]
    shown = running + waiting[:40] + finished
    extra = await _posters(session, shown)

    def view(r: TranslationRequest) -> dict:
        return {**request_summary(r), **extra[r.id], "phase": tr.phase(r.id), "running": tr.is_running(r.id)}

    return {
        "paused": tr.paused,
        "batches": [await _batch_view(session, b, services) for b in batches],
        "running": [view(r) for r in running],
        "waiting": [view(r) for r in waiting[:40]],
        "waiting_total": len(waiting),
        "finished": [view(r) for r in finished],
        "check": {"titles": to_check[0], "lines": int(to_check[1]), "first_id": to_check[2]},
        "seconds_left": round(left),
    }


@router.post("/queue/pause")
async def pause(services: Services = Depends(get_services)):
    await services.translator.pause()
    return {"ok": True}


@router.post("/queue/resume")
async def resume(body: ResumeIn, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """Continue everything that is paused. ``cap_usd`` raises the limit of the batches that ran into it."""
    for b in (await session.execute(select(Batch).where(Batch.status == "paused"))).scalars():
        if b.paused_reason == "cap":
            if body.no_cap:
                b.cap_usd = None
            elif body.cap_usd:
                b.cap_usd = body.cap_usd
            else:
                raise HTTPException(409, "This batch reached its spending limit. Raise the limit to continue.")
        b.status, b.paused_reason = "running", None
        services.translator.forget_pause(b.id)
        bus.publish("batch.changed", {"id": b.id, "status": "running"})
    await session.commit()
    await services.translator.resume()
    return {"ok": True}


@router.post("/batches/{batch_id}/cancel")
async def cancel_batch(batch_id: int, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """Stop a batch. Subtitles that are already finished stay."""
    batch = await session.get(Batch, batch_id)
    if batch is None:
        raise HTTPException(404, "batch not found")
    batch.status, batch.paused_reason = "cancelled", None
    ids = list(
        (
            await session.execute(
                select(TranslationRequest.id).where(TranslationRequest.batch_id == batch_id, TranslationRequest.status.in_(ACTIVE))
            )
        ).scalars()
    )
    waiting = [i for i in ids if not services.translator.is_running(i)]
    await session.execute(update(TranslationRequest).where(TranslationRequest.id.in_(waiting)).values(status="cancelled"))
    await session.commit()
    for i in ids:
        if i not in waiting:
            await services.translator.cancel(i)
    bus.publish("batch.changed", {"id": batch_id, "status": "cancelled"})
    await services.translator.enqueue()
    return {"ok": True, "stopped": len(ids)}
