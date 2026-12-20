from __future__ import annotations

import re
import uuid
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_session
from ..deps import Services, ensure_path_allowed, get_services
from ..models import Cue, Job, TranslationCache
from ..schemas import CueOut, CuePatch, JobOut, TranslateRequest
from ..services.parser import SUB_EXTS
from ..services.router import PROMPT_VERSION
from ..services.worker import ACTIVE_STATUSES, JobOptions, cache_key, create_job

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


async def _job(session: AsyncSession, jid: int) -> Job:
    j = await session.get(Job, jid)
    if not j:
        raise HTTPException(404, "job not found")
    return j


@router.get("", response_model=dict)
async def list_jobs(
    status: str | None = None,
    limit: int = Query(50, le=500),
    offset: int = 0,
    session: AsyncSession = Depends(get_session),
):
    stmt = select(Job)
    if status:
        stmt = stmt.where(Job.status.in_(status.split(",")))
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    rows = (await session.execute(stmt.order_by(Job.id.desc()).limit(limit).offset(offset))).scalars()
    counts = dict((await session.execute(select(Job.status, func.count()).group_by(Job.status))).all())
    return {"total": total, "counts": counts, "items": [JobOut.model_validate(r).model_dump(mode="json") for r in rows]}


@router.post("/translate", response_model=JobOut, status_code=202)
async def translate(body: TranslateRequest, session: AsyncSession = Depends(get_session), svc: Services = Depends(get_services)):
    ensure_path_allowed(body.file_path)
    if body.output_path:
        ensure_path_allowed(body.output_path)
    job, created = await create_job(session, body.file_path, body.output_profile, body.glossary_id, body.output_path, body.force)
    if created:
        await svc.queue.enqueue(job.id, JobOptions(sdh_mode=body.sdh_mode))
    return job


@router.post("/upload", response_model=JobOut, status_code=202)
async def upload(
    file: UploadFile = File(...),
    output_profile: str | None = Form(None),
    glossary_id: int | None = Form(None),
    sdh_mode: str | None = Form(None),
    session: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_services),
):
    name = Path(file.filename or "upload.srt").name
    if Path(name).suffix.lower() not in SUB_EXTS:
        raise HTTPException(415, "upload a .srt/.ass/.ssa/.vtt file")
    safe = re.sub(r"[^\w.\- ]", "_", name)
    dest_dir = get_settings().config_dir / "uploads" / uuid.uuid4().hex[:8]
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / safe
    data = await file.read()
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "subtitle too large")
    dest.write_bytes(data)
    job, _ = await create_job(session, str(dest), output_profile, glossary_id)
    await svc.queue.enqueue(job.id, JobOptions(sdh_mode=sdh_mode))
    return job


@router.get("/{jid}", response_model=JobOut)
async def get_job(jid: int, session: AsyncSession = Depends(get_session)):
    return await _job(session, jid)


@router.delete("/{jid}", status_code=204)
async def delete_job(jid: int, session: AsyncSession = Depends(get_session)):
    j = await session.get(Job, jid)
    if j:
        if j.status in ACTIVE_STATUSES and j.status != "queued":
            raise HTTPException(409, "job is running")
        await session.delete(j)
        await session.commit()


@router.post("/{jid}/retry", response_model=JobOut, status_code=202)
async def retry_job(jid: int, session: AsyncSession = Depends(get_session), svc: Services = Depends(get_services)):
    j = await _job(session, jid)
    if j.status in ACTIVE_STATUSES:
        return j
    j.status, j.error_message = "queued", None
    await session.commit()
    await svc.queue.enqueue(j.id)
    return j


@router.get("/{jid}/cues", response_model=list[CueOut])
async def list_cues(jid: int, status: str | None = None, session: AsyncSession = Depends(get_session)):
    await _job(session, jid)
    stmt = select(Cue).where(Cue.job_id == jid)
    if status:
        stmt = stmt.where(Cue.status.in_(status.split(",")))
    return list((await session.execute(stmt.order_by(Cue.cue_index))).scalars())


@router.patch("/{jid}/cues/{cid}", response_model=CueOut)
async def patch_cue(
    jid: int, cid: int, body: CuePatch, session: AsyncSession = Depends(get_session), svc: Services = Depends(get_services)
):
    job = await _job(session, jid)
    cue = await session.get(Cue, cid)
    if not cue or cue.job_id != jid:
        raise HTTPException(404, "cue not found")
    cue.translated_text = body.translated_text.strip()
    cue.status, cue.flag_reason = "ok", None
    # a human correction is the best translation we have: update the cache for this model/glossary
    if job.provider_id:
        from ..models import Provider
        from ..services.glossary import load_glossary

        prov = await session.get(Provider, job.provider_id)
        if prov:
            g = await load_glossary(session, job.glossary_id)
            key = cache_key(cue.source_text, cue.detected_lang, prov.model_name, PROMPT_VERSION, g.hash)
            await session.merge(
                TranslationCache(cache_key=key, source_lang=cue.detected_lang, model_name=prov.model_name,
                                 prompt_version=PROMPT_VERSION, glossary_hash=g.hash, translated_text=cue.translated_text)
            )
    await session.commit()
    if job.status in ("completed", "needs_review"):
        await svc.pipeline.rewrite_output(session, job)
    await session.refresh(cue)
    return cue


@router.post("/{jid}/retranslate-flagged", response_model=JobOut, status_code=202)
async def retranslate_flagged(
    jid: int, bg: BackgroundTasks, session: AsyncSession = Depends(get_session), svc: Services = Depends(get_services)
):
    job = await _job(session, jid)
    if job.status in ACTIVE_STATUSES:
        raise HTTPException(409, "job is running")
    bg.add_task(svc.pipeline.retranslate_flagged, jid)
    return job


@router.get("/{jid}/download")
async def download(jid: int, session: AsyncSession = Depends(get_session)):
    job = await _job(session, jid)
    p = Path(job.output_path)
    if not p.is_file():
        raise HTTPException(404, "output not written yet")
    media = "text/x-ssa" if p.suffix == ".ass" else "application/x-subrip"
    return FileResponse(p, media_type=media, filename=p.name)
