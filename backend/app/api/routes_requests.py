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
from ..config import redact
from ..deps import Authed, Services, ensure_path_allowed, get_db, get_services
from ..models import Batch, EditNote, Episode, Movie, Subtitle, TranslationLine, TranslationRequest
from ..services.events import bus
from ..services import files, frames, undo
from ..services.router import ProviderError
from ..services.translator import (
    UNATTENDED,
    ACTIVE,
    RequestSpec,
    UserError,
    create_request,
    needs_look,
    render,
    request_summary,
    timing_view,
)
from .views import iso

router = APIRouter(prefix="/api/requests", tags=["requests"], dependencies=[Authed])


class FileRequest(BaseModel):
    source_path: str
    target_lang: str = "he"
    sdh_mode: Literal["translate", "strip_tags", "skip"] | None = None


class LineEdit(BaseModel):
    target: str | None = Field(None, max_length=2000)  # omitted = the line is fine as it is


class ResumeIn(BaseModel):
    fix_timing: bool = True  # when the subtitle came too early or too late: correct it, or translate it as it is


class FixIn(BaseModel):
    kind: Literal["shorter", "casual", "formal", "speaker_f", "speaker_m", "to_f", "to_m", "to_women", "to_group", "again"]


class PeopleIn(BaseModel):
    names: list[str] = Field(min_length=1, max_length=20)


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
        "speaker": ln.speaker,
        "addressee": ln.addressee,
        "check": needs_look(ln),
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
async def get_request(request_id: int, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    r = await _req(session, request_id)
    lines = (
        await session.execute(
            select(TranslationLine).where(TranslationLine.request_id == r.id).order_by(TranslationLine.position)
        )
    ).scalars()
    return {
        **request_summary(r),
        "phase": services.translator.phase(r.id),
        "timing": timing_view(r),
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
async def resume_request(
    request_id: int, body: ResumeIn | None = None,
    session: AsyncSession = Depends(get_db), services: Services = Depends(get_services),
):
    """Continue a cancelled / failed request from where it stopped."""
    r = await _req(session, request_id)
    if r.status in ACTIVE:
        raise HTTPException(409, "request is already active")
    r.status, r.error, r.completed_at = "pending", None, None
    if (body and not body.fix_timing) or not await services.translator.use_track(session, r):
        services.translator.accept_timing(r, body.fix_timing if body else True)
        await services.translator.prefer_file(session, r)
    batch = await session.get(Batch, r.batch_id) if r.batch_id else None
    if batch is not None and batch.status != "running":
        r.batch_id = None  # on its own now, not held back by its batch
    await session.commit()
    await services.translator.journal.resolve(f"request:{r.id}")
    bus.publish("request.progress", request_summary(r))
    await services.translator.enqueue(r.id)
    return {"ok": True}


class SourceIn(BaseModel):
    path: str


async def _stopped(session: AsyncSession, request_id: int) -> tuple[TranslationRequest, Movie | Episode]:
    r = await _req(session, request_id)
    if r.status not in ("failed", "cancelled"):
        raise HTTPException(409, "Only a title that failed or was stopped can start from another subtitle.")
    owner = await session.get(Movie, r.movie_id) if r.movie_id else await session.get(Episode, r.episode_id) if r.episode_id else None
    if owner is None:
        raise HTTPException(404, "That title is no longer in the library.")
    await session.refresh(owner, ["subtitles"])
    return r, owner


def _others(r: TranslationRequest, owner: Movie | Episode) -> list[Subtitle]:
    return [s for s in owner.subtitles if s.path != r.source_path and s.kind in ("sidecar", "embedded") and s.caption not in ("forced", "dual")
            and not s.created_by_us and not (s.lang and languages.same_language(s.lang, r.target_lang))]


@router.get("/{request_id}/sources")
async def other_sources(request_id: int, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """The other subtitles this title could be translated from. Looks in the folder first."""
    r, _ = await _stopped(session, request_id)
    await services.library.look(movie_id=r.movie_id, episode_id=r.episode_id)
    r, owner = await _stopped(session, request_id)
    return [{"path": s.path, "lang": s.lang, "lang_name": languages.name(s.lang) if s.lang else "Unknown language", "caption": s.caption,
             "kind": s.kind, "title": s.title} for s in _others(r, owner)]


@router.post("/{request_id}/source")
async def use_other_source(
    request_id: int, body: SourceIn, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services),
):
    """Translate the title from another subtitle. The failed request makes way for a new one."""
    r, owner = await _stopped(session, request_id)
    if not any(s.path == body.path for s in _others(r, owner)):
        raise HTTPException(404, "That subtitle is no longer there.")
    old = json.loads(r.options_json or "{}")
    options = {k: old[k] for k in ("sdh_mode", "fresh", "pick") if k in old}
    # what a person asked to replace may be replaced; what ran on its own may not
    kw = {"targets": [r.target_lang], "respect_rules": False, "allow_overwrite": r.trigger not in UNATTENDED,
          "source_path": body.path, "options": options or None, "context_level": r.context_level}
    a = services.automation
    d = await (a.queue_movie(r.movie_id, "manual", **kw) if r.movie_id else a.queue_episode(r.episode_id, "manual", **kw))
    if not d.specs:
        why = {"monthly budget reached": "The monthly budget is spent.", "file not found": "The video of this title can't be found."}
        raise HTTPException(409, why.get(d.reason or "", f"This title already has a subtitle in {languages.name(r.target_lang)}."))
    mine = TranslationRequest.movie_id == r.movie_id if r.movie_id else TranslationRequest.episode_id == r.episode_id
    q = select(TranslationRequest.id).where(mine, TranslationRequest.source_path == body.path).order_by(TranslationRequest.id.desc())
    new = (await session.execute(q)).scalars().first()
    await session.delete(r)
    await session.commit()
    await services.translator.journal.resolve(f"request:{request_id}")
    bus.publish("request.deleted", {"id": request_id})
    return {"ok": True, "id": new}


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
    text = body.target.strip() if body.target is not None else None
    ln.reviewed = True
    if text is not None and text != (ln.target or ""):
        if services.store["learn_enabled"] and ln.target and ln.status != "edited":
            show_id = None
            if r.episode_id:
                ep = await session.get(Episode, r.episode_id)
                show_id = ep.show_id if ep else None
            session.add(EditNote(request_id=r.id, movie_id=r.movie_id, show_id=show_id, target_lang=r.target_lang,
                                 source=ln.source, before=ln.target, after=text))
        ln.target = text
        ln.status, ln.flag_reason, ln.service_name, ln.warnings = "edited", None, "manual", None
    elif ln.status == "flagged" and ln.target:
        ln.status, ln.flag_reason = "edited", None  # accepted as it is
    await session.commit()
    saved = True
    if r.status in ("completed", "needs_review"):
        saved = await services.translator.rewrite_output(session, r)
    # saved = False: the subtitle file was replaced or changed outside TransArr and was left alone
    return {"ok": True, "saved": saved, "line": _line_view(ln), "request": request_summary(r)}


@router.post("/check-all")
async def check_all(session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """Mark the lines still to check in every finished title as checked."""
    reqs = list((await session.execute(select(TranslationRequest).where(TranslationRequest.status == "needs_review"))).scalars())
    n = 0
    for r in reqs:
        n += await services.translator.check_rest(session, r)
    return {"ok": True, "checked": n, "left": sum(r.flagged_lines for r in reqs)}


@router.post("/{request_id}/check-rest")
async def check_rest(request_id: int, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """Mark all lines that are still to check as checked."""
    r = await _req(session, request_id)
    if r.status not in ("completed", "needs_review"):
        raise HTTPException(409, "Wait until the translation has finished.")
    n = await services.translator.check_rest(session, r)
    return {"ok": True, "checked": n, "left": r.flagged_lines}


@router.post("/{request_id}/save")
async def save_file(request_id: int, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """Write the subtitle file again, also over a file someone else put there. Only on the user's own request."""
    r = await _req(session, request_id)
    if r.status not in ("completed", "needs_review"):
        raise HTTPException(409, "There is no finished translation to save.")
    await services.translator.rewrite_output(session, r, replace=True)
    return {"ok": True}


async def _finished(session: AsyncSession, request_id: int, services: Services) -> TranslationRequest:
    r = await _req(session, request_id)
    if r.status not in ("completed", "needs_review") or services.translator.phase(r.id):
        raise HTTPException(409, "Wait until this title is finished, then try again.")
    return r


@router.post("/{request_id}/timing")
async def check_timing(request_id: int, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """Compare the lines with the sound of the video. The answer follows as a ``request.progress`` event."""
    r = await _finished(session, request_id, services)
    if not r.video_path or not Path(r.video_path).is_file():
        raise HTTPException(409, "The video isn't there. Sync the library, then try again.")
    services.translator.start_timing_check(r)
    return {"ok": True}


@router.post("/{request_id}/timing/{what}")
async def move_lines(
    request_id: int, what: Literal["fix", "undo"], session: AsyncSession = Depends(get_db), services: Services = Depends(get_services),
):
    """Move the lines to where the sound is and save the subtitle, or put them back."""
    r = await _finished(session, request_id, services)
    try:
        return {"ok": True, "saved": await services.translator.move_lines(session, r, back=what == "undo")}
    except UserError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/{request_id}/lines/{line_id}/fix")
async def fix_line(request_id: int, line_id: int, body: FixIn, services: Services = Depends(get_services)):
    """Ask the AI for another version of one line. Nothing is saved until the user accepts it."""
    try:
        return {"text": await services.translator.suggest_fix(request_id, line_id, body.kind)}
    except (UserError, ValueError) as e:
        raise HTTPException(409, str(e)) from e
    except ProviderError as e:
        raise HTTPException(502, redact(f"The AI service did not answer: {e}")) from e


@router.post("/{request_id}/retranslate-people")
async def retranslate_people(request_id: int, body: PeopleIn, services: Services = Depends(get_services)):
    """After correcting a character: translate only the lines said by or to them again."""
    r = await services.translator.reset_for_retry(request_id, people=body.names)
    if r is None:
        raise HTTPException(404, "request not found")
    return {"ok": True}


@router.get("/{request_id}/frame")
async def video_frame(
    request_id: int, at: int = Query(0, ge=0), session: AsyncSession = Depends(get_db)
):
    """A still from the video at ``at`` milliseconds, to see a line where it appears."""
    r = await _req(session, request_id)
    owner = await session.get(Movie, r.movie_id) if r.movie_id else await session.get(Episode, r.episode_id) if r.episode_id else None
    video = (owner.file_path if owner else None) or r.video_path
    picture = await frames.frame(video, at) if video else None
    if picture is None:
        raise HTTPException(404, "no picture")
    return FileResponse(picture, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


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
        if await files.is_foreign(session, r.output_path):
            raise HTTPException(409, "This file was not made by TransArr, or was changed since. Delete it yourself if you want it gone.")
        try:
            await undo.keep(session, services.store, r.output_path, "deleted", title=r.title, lang=r.target_lang,
                            movie_id=r.movie_id, episode_id=r.episode_id)
            p.unlink(missing_ok=True)
        except OSError as e:
            raise HTTPException(409, "The file can't be deleted. Check that TransArr may write to the media folder.") from e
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


class CompareBody(BaseModel):
    service_ids: list[int] = Field(min_length=1, max_length=4)
    start: int = Field(0, ge=0)
    count: int = Field(12, ge=1, le=30)


@router.post("/{request_id}/compare")
async def compare(request_id: int, body: CompareBody, services: Services = Depends(get_services)):
    """The same scene through each chosen service. Nothing is written to the subtitle."""
    try:
        return await services.comparer.run(request_id, body.service_ids, body.start, body.count)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
