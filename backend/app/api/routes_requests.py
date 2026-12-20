"""Translation requests: list, detail with lines, cancel / resume / retry, line edits, download."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import languages
from ..deps import Authed, Services, ensure_path_allowed, get_db, get_services
from ..models import TranslationLine, TranslationRequest
from ..services.events import bus
from ..services.translator import ACTIVE, RequestSpec, create_request, render, request_summary
from .views import iso

router = APIRouter(prefix="/api/requests", tags=["requests"], dependencies=[Authed])


class FileRequest(BaseModel):
    source_path: str
    target_lang: str = "he"
    sdh_mode: Literal["translate", "strip_tags", "skip"] | None = None


class LineEdit(BaseModel):
    target: str = Field(max_length=2000)


class DeleteMany(BaseModel):
    ids: list[int] | None = None
    statuses: list[str] | None = None  # e.g. ["completed", "cancelled"]


def _line_view(ln: TranslationLine) -> dict:
    return {
        "id": ln.id,
        "position": ln.position,
        "start_ms": ln.start_ms,
        "end_ms": ln.end_ms,
        "source": ln.source,
        "target": ln.target,
        "status": ln.status,
        "flag_reason": ln.flag_reason,
        "warnings": ln.warnings,
        "detected_lang": ln.detected_lang,
        "is_secondary": ln.is_secondary,
        "service_name": ln.service_name,
        "retry_count": ln.retry_count,
        "cache_hit": ln.cache_hit,
    }


async def _req(session: AsyncSession, request_id: int) -> TranslationRequest:
    r = await session.get(TranslationRequest, request_id)
    if r is None:
        raise HTTPException(404, "request not found")
    return r


@router.get("")
async def list_requests(
    status: str | None = Query(None, description="comma separated; 'active' = pending,in_progress"),
    q: str = "",
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
):
    query = select(TranslationRequest)
    count_q = select(func.count()).select_from(TranslationRequest)
    if status:
        sts = [s.strip() for s in status.split(",") if s.strip()]
        if "active" in sts:
            sts = [s for s in sts if s != "active"] + list(ACTIVE)
        query = query.where(TranslationRequest.status.in_(sts))
        count_q = count_q.where(TranslationRequest.status.in_(sts))
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.where(or_(TranslationRequest.title.ilike(like), TranslationRequest.output_path.ilike(like)))
        count_q = count_q.where(or_(TranslationRequest.title.ilike(like), TranslationRequest.output_path.ilike(like)))
    total = (await session.execute(count_q)).scalar() or 0
    rows = (
        await session.execute(
            query.order_by(
                # active first, then newest
                (TranslationRequest.status.in_(ACTIVE)).desc(), TranslationRequest.id.desc()
            ).offset((page - 1) * size).limit(size)
        )
    ).scalars()
    counts = dict(
        (await session.execute(select(TranslationRequest.status, func.count()).group_by(TranslationRequest.status))).all()
    )
    return {"total": total, "page": page, "size": size, "counts": counts, "items": [request_summary(r) for r in rows]}


@router.post("")
async def create_file_request(body: FileRequest, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """Translate any subtitle file under the media folder (not tied to a library item)."""
    p = ensure_path_allowed(body.source_path)
    if not p.exists():
        raise HTTPException(404, "source file not found")
    target = languages.normalize(body.target_lang)
    if not target:
        raise HTTPException(422, "unknown target language")
    spec = RequestSpec(
        source_path=body.source_path, target_lang=target, title=Path(body.source_path).name, trigger="api",
        options={"sdh_mode": body.sdh_mode} if body.sdh_mode else {},
    )
    req, created = await create_request(session, services.store, spec)
    if created:
        await services.translator.enqueue(req.id)
    return {"created": created, **request_summary(req)}


@router.get("/{request_id}")
async def get_request(request_id: int, session: AsyncSession = Depends(get_db)):
    r = await _req(session, request_id)
    lines = (
        await session.execute(
            select(TranslationLine).where(TranslationLine.request_id == r.id).order_by(TranslationLine.position)
        )
    ).scalars()
    return {
        **request_summary(r),
        "source_path": r.source_path,
        "output_path": r.output_path,
        "detected_lang": r.detected_lang,
        "secondary_langs": json.loads(r.secondary_langs_json or "[]"),
        "tokens_in": r.tokens_in,
        "tokens_out": r.tokens_out,
        "started_at": iso(r.started_at),
        "rtl": languages.is_rtl(r.target_lang),
        "output_exists": Path(r.output_path).exists(),
        "lines": [_line_view(ln) for ln in lines],
    }


@router.post("/{request_id}/cancel")
async def cancel_request(request_id: int, services: Services = Depends(get_services)):
    if not await services.translator.cancel(request_id):
        raise HTTPException(409, "request is not active")
    return {"ok": True}


@router.post("/{request_id}/resume")
async def resume_request(request_id: int, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """Continue a cancelled / failed request from where it stopped."""
    r = await _req(session, request_id)
    if r.status in ACTIVE:
        raise HTTPException(409, "request is already active")
    r.status, r.error, r.completed_at = "pending", None, None
    await session.commit()
    bus.publish("request.progress", request_summary(r))
    await services.translator.enqueue(r.id)
    return {"ok": True}


@router.post("/{request_id}/retry")
async def retry_request(request_id: int, services: Services = Depends(get_services)):
    """Start over: discard all lines and translate again."""
    r = await services.translator.reset_for_retry(request_id, only_flagged=False)
    if r is None:
        raise HTTPException(404, "request not found")
    return {"ok": True}


@router.post("/{request_id}/retranslate-flagged")
async def retranslate_flagged(request_id: int, services: Services = Depends(get_services)):
    r = await services.translator.reset_for_retry(request_id, only_flagged=True)
    if r is None:
        raise HTTPException(404, "request not found")
    return {"ok": True}


@router.patch("/{request_id}/lines/{line_id}")
async def edit_line(
    request_id: int, line_id: int, body: LineEdit,
    session: AsyncSession = Depends(get_db), services: Services = Depends(get_services),
):
    r = await _req(session, request_id)
    if r.status in ACTIVE:
        raise HTTPException(409, "wait until the request has finished")
    ln = await session.get(TranslationLine, line_id)
    if ln is None or ln.request_id != r.id:
        raise HTTPException(404, "line not found")
    ln.target = body.target.strip()
    ln.status, ln.flag_reason, ln.service_name = "edited", None, "manual"
    await session.commit()
    if r.status in ("completed", "needs_review"):
        await services.translator.rewrite_output(session, r)
    return {"ok": True, "line": _line_view(ln), "request": request_summary(r)}


@router.get("/{request_id}/download")
async def download(request_id: int, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    r = await _req(session, request_id)
    name = Path(r.output_path).name
    if Path(r.output_path).exists():
        return FileResponse(r.output_path, filename=name, media_type="application/x-subrip")
    lines = list(
        (await session.execute(select(TranslationLine).where(TranslationLine.request_id == r.id))).scalars()
    )
    if not lines:
        raise HTTPException(404, "nothing translated yet")
    content = render(r, lines, services.store)
    return Response(
        content.encode("utf-8"), media_type="application/x-subrip",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.delete("/{request_id}")
async def delete_request(
    request_id: int, delete_file: bool = False,
    session: AsyncSession = Depends(get_db), services: Services = Depends(get_services),
):
    r = await _req(session, request_id)
    if r.status in ACTIVE:
        await services.translator.cancel(r.id)
    if delete_file:
        p = ensure_path_allowed(r.output_path)
        p.unlink(missing_ok=True)
        if r.movie_id or r.episode_id:
            await services.library.rescan(movie_id=r.movie_id, episode_id=r.episode_id)
    await session.delete(r)
    await session.commit()
    bus.publish("request.deleted", {"id": request_id})
    return {"ok": True}


@router.post("/clear")
async def clear_requests(body: DeleteMany, session: AsyncSession = Depends(get_db)):
    """Remove finished requests from the list (files are kept)."""
    q = select(TranslationRequest).where(TranslationRequest.status.not_in(ACTIVE))
    if body.ids:
        q = q.where(TranslationRequest.id.in_(body.ids))
    if body.statuses:
        q = q.where(TranslationRequest.status.in_(body.statuses))
    n = 0
    for r in (await session.execute(q)).scalars():
        await session.delete(r)
        n += 1
    await session.commit()
    bus.publish("request.deleted", {"id": None})
    return {"ok": True, "removed": n}
