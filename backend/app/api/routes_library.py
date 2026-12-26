"""Movies and TV shows: browse with subtitle status, include/exclude, delays, translate, rescan."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .. import languages
from ..deps import Authed, Services, get_db, get_services
from ..models import Episode, Movie, Season, Show, TranslationRequest
from ..services import files, undo
from ..services.automation import episode_title, movie_title
from ..services.events import bus
from ..services.selection import missing_targets, pick_source
from ..services.translator import ACTIVE, RequestSpec, output_path_for
from .views import episode_view, iso, movie_view, show_view

router = APIRouter(prefix="/api", tags=["library"], dependencies=[Authed])

Filter = Literal["all", "missing", "has_source", "no_source", "translating", "needs_review", "excluded", "no_subtitles", "file_missing"]


class IncludePatch(BaseModel):
    include: bool | None = None
    delay_hours: int | None = Field(None, ge=0, le=24 * 60)
    clear_delay: bool = False


class TranslateBody(BaseModel):
    target_lang: str | None = None  # default: every missing target
    source_path: str | None = None  # default: best source
    sdh_mode: Literal["translate", "strip_tags", "skip"] | None = None
    overwrite: bool = True
    fresh: bool = False  # do not reuse lines translated before
    context_level: Literal["quick", "scene", "full"] | None = None
    service_id: int | None = None  # default: the first service in Settings
    model: str | None = Field(None, max_length=200)


class BulkBody(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)
    action: Literal["include", "exclude", "translate", "rescan"]


async def _request_map(session: AsyncSession, column) -> dict[int, dict[str, TranslationRequest]]:  # noqa: ANN001
    """Latest active or needs-review request per (media id, target)."""
    rows = (
        await session.execute(
            select(TranslationRequest)
            .where(column.is_not(None), TranslationRequest.status.in_(ACTIVE + ("needs_review",)))
            .order_by(TranslationRequest.id)
        )
    ).scalars()
    out: dict[int, dict[str, TranslationRequest]] = {}
    for r in rows:
        out.setdefault(getattr(r, column.key), {})[r.target_lang] = r
    return out


def _matches(view: dict, flt: str) -> bool:
    targets = view["targets"].values()
    if flt == "missing":
        return not view["file_missing"] and any(t["state"] != "have" for t in targets)
    if flt == "has_source":
        return view["source"] is not None
    if flt == "no_source":
        return view["source"] is None
    if flt == "translating":
        return any(t["request"] and t["request"]["status"] in ACTIVE for t in targets)
    if flt == "needs_review":
        return any(t["request"] and t["request"]["status"] == "needs_review" for t in targets)
    if flt == "excluded":
        return not view["include"]
    if flt == "no_subtitles":
        return not view["subtitles"]
    if flt == "file_missing":
        return view["file_missing"]
    return True


def _options(body: TranslateBody) -> dict | None:
    out: dict = {"sdh_mode": body.sdh_mode} if body.sdh_mode else {}
    if body.service_id:
        out["pick"] = {"service": body.service_id, "model": body.model}
    return {**out, "fresh": True} if body.fresh else out or None


async def _title_of(services: Services, owner: Movie | Episode) -> str:
    if isinstance(owner, Movie):
        return movie_title(owner)
    async with services.sessionmaker() as session:
        show = await session.get(Show, owner.show_id)
        return episode_title(show, owner) if show else owner.title or "Episode"


async def _fix_direction(services: Services, owner: Movie | Episode) -> dict:
    """Write the title's right-to-left subtitle files again with today's direction marks. Free: nothing is translated."""
    subs = [s for s in owner.subtitles
            if s.kind == "sidecar" and s.lang and languages.is_rtl(s.lang) and s.path.lower().endswith(".srt")]
    langs = {s.path: s.lang for s in subs if Path(s.path).is_file()}
    paths = list(langs)
    if not paths:
        raise HTTPException(404, "There is no right-to-left .srt file next to this video.")
    async with services.sessionmaker() as session:
        q = select(TranslationRequest.id).where(TranslationRequest.output_path.in_(paths), TranslationRequest.status.in_(ACTIVE))
        if (await session.execute(q)).first():
            raise HTTPException(409, "This title is being translated. Wait until it has finished.")
    try:
        title = await _title_of(services, owner)
        ids = {"movie_id": owner.id} if isinstance(owner, Movie) else {"episode_id": owner.id}
        fixed = sum([await services.translator.fix_direction(p, title, langs[p], **ids) for p in paths])
    except OSError as e:
        raise HTTPException(409, "The file can't be changed. Check that TransArr may write to the media folder.") from e
    if fixed:
        movie = isinstance(owner, Movie)
        await services.library.notify_written(owner.id if movie else None, None if movie else owner.id)
    return {"ok": True, "fixed": fixed}


class SubtitlePath(BaseModel):
    path: str = Field(max_length=2000)


async def _delete_subtitle(services: Services, owner: Movie | Episode, path: str) -> dict:
    """The user deletes a translation, also one TransArr did not make. Never a subtitle in a source language."""
    targets = {t.split("-")[0] for t in services.store["target_languages"]}
    sub = next((s for s in owner.subtitles if s.path == path and s.kind == "sidecar"), None)
    if sub is None or not sub.lang or sub.lang.split("-")[0] not in targets:
        raise HTTPException(404, "That file is not a translation of this title. Press Look again, then try once more.")
    async with services.sessionmaker() as session:
        q = select(TranslationRequest).where(TranslationRequest.output_path == path)
        reqs = list((await session.execute(q)).scalars())
        if any(r.status in ACTIVE for r in reqs):
            raise HTTPException(409, "This title is being translated. Stop it first, then delete the file.")
        ours = not await files.is_foreign(session, path)
        movie = isinstance(owner, Movie)
        try:
            kept = await undo.keep(session, services.store, path, "deleted", title=await _title_of(services, owner), lang=sub.lang,
                                   movie_id=owner.id if movie else None, episode_id=None if movie else owner.id)
            await asyncio.to_thread(Path(path).unlink, missing_ok=True)
        except OSError as e:
            raise HTTPException(409, "The file can't be deleted. Check that TransArr may write to the media folder.") from e
        gone = [r.id for r in reqs if ours and r.status in ("completed", "needs_review")]
        for r in reqs:
            if r.id in gone:
                await session.delete(r)
        await session.commit()
    for rid in gone:
        bus.publish("request.deleted", {"id": rid})
    await services.library.notify_written(owner.id if movie else None, None if movie else owner.id)
    return {"ok": True, "kept_id": kept.id if kept else None}


async def _models(services: Services, owner: Movie | Episode | None, source_path: str | None) -> list[dict]:
    if owner is None:
        raise HTTPException(404, "That title is no longer in the library.")
    return await services.advisor.for_title(owner, source_path)


@router.get("/movies/{movie_id}/models")
async def movie_models(
    movie_id: int, source_path: str | None = None, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services),
):
    """The AI services and models for this title, with an estimated price each. Nothing is sent to them."""
    return await _models(services, await session.get(Movie, movie_id, options=[selectinload(Movie.subtitles)]), source_path)


@router.get("/episodes/{episode_id}/models")
async def episode_models(
    episode_id: int, source_path: str | None = None, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services),
):
    return await _models(services, await session.get(Episode, episode_id, options=[selectinload(Episode.subtitles)]), source_path)


class CheckedPaths(BaseModel):
    paths: list[str] = Field(max_length=20000)


@router.get("/checkup")
async def checkup(services: Services = Depends(get_services)):
    """Subtitle files in the library with the punctuation on the wrong side, or that don't fit the sound."""
    return await services.checkup.listing()


@router.post("/checkup/fix")
async def fix_checked(body: CheckedPaths, services: Services = Depends(get_services)):
    return await services.checkup.fix(body.paths)


@router.post("/checkup/dismiss")
async def dismiss_checked(body: SubtitlePath, services: Services = Depends(get_services)):
    if not await services.checkup.dismiss(body.path):
        raise HTTPException(404, "That file is no longer on the list.")
    return {"ok": True}


@router.get("/matching")
async def matching(services: Services = Depends(get_services)):
    """Files whose timing is being corrected right now."""
    return {"paths": list(services.retimer.busy)}


@router.post("/movies/{movie_id}/match-timing")
async def match_movie(movie_id: int, services: Services = Depends(get_services)):
    return _matching(services, await services.retimer.find([movie_id], []))


@router.post("/episodes/{episode_id}/match-timing")
async def match_episode(
    episode_id: int, season: bool = False, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services),
):
    """Correct the timing of this episode's translated file, or of every one in its ``season``."""
    ids = [episode_id]
    if season:
        ep = await session.get(Episode, episode_id)
        if ep is None:
            raise HTTPException(404, "episode not found")
        ids = list((await session.execute(select(Episode.id).where(
            Episode.show_id == ep.show_id, Episode.season_number == ep.season_number))).scalars())
    return _matching(services, await services.retimer.find([], ids))


def _matching(services: Services, found: list) -> dict:
    if not found:
        raise HTTPException(409, "There is no translated SRT file to correct, or it's being translated right now.")
    return {"started": services.retimer.start(found)}


@router.get("/kept")
async def kept_files(movie_id: int | None = None, episode_id: int | None = None, services: Services = Depends(get_services)):
    """Subtitle files that were replaced, changed or deleted, newest first."""
    return {"enabled": services.store["undo_enabled"], "days": services.store["undo_days"], "files": await services.undo.listing(movie_id, episode_id)}


@router.post("/kept/{kept_id}/put-back")
async def put_back(kept_id: int, services: Services = Depends(get_services)):
    try:
        r = await services.undo.put_back(kept_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except undo.CannotUndo as e:
        raise HTTPException(409, str(e)) from e
    if r.movie_id or r.episode_id:
        await services.library.notify_written(r.movie_id, r.episode_id)
    return {"ok": True, "title": r.title}


def _decision_message(d) -> dict:  # noqa: ANN001
    return {"queued": len(d.specs), "reason": None if d.specs else d.reason}


# ============================================================================ poster wall
def _wall_state(owner: Movie | Episode, services: Services, reqs: dict[str, TranslationRequest]) -> str:
    """busy | check | need | none (nothing to translate from) | wrong (named Hebrew, isn't) | lost (video not found) | ready"""
    s = services.store
    if any(r.status in ACTIVE for r in reqs.values()):
        return "busy"
    if any(r.status == "needs_review" for r in reqs.values()):
        return "check"
    missing = missing_targets(owner.subtitles, s["target_languages"], s["first_target_only"], s["count_embedded_targets"])
    if not missing:
        return "ready"
    if not owner.file_path or owner.file_missing:
        return "lost"
    source = pick_source(
        owner.subtitles, s["source_languages"], s["target_languages"], s["prefer_non_sdh_source"], s["use_embedded_subtitles"]
    )
    if source is None:
        return "none"
    # a file with the right name but in another language is never replaced on its own
    taken = {x.path for x in owner.subtitles if x.kind == "sidecar"}
    wanted = [output_path_for(s, RequestSpec(source_path=source.path, target_lang=t, title="", video_path=owner.file_path, source_caption=source.caption)) for t in missing]
    return "wrong" if all(w in taken for w in wanted) else "need"


@router.get("/library/wall")
async def wall(session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """Every movie and show in one small list, with the one thing to say about each."""
    movie_reqs = await _request_map(session, TranslationRequest.movie_id)
    episode_reqs = await _request_map(session, TranslationRequest.episode_id)
    items: list[dict] = []
    need = {"movies": 0, "episodes": 0}

    def add(kind: str, x: Movie | Show, counts: dict[str, int], reqs: list[TranslationRequest]) -> None:
        active = [r for r in reqs if r.status in ACTIVE]
        check = [r for r in reqs if r.status == "needs_review"]
        state = next((k for k in ("busy", "need", "check", "wrong", "none", "lost") if counts.get(k)), "ready")
        items.append({
            "kind": kind, "id": x.id, "title": x.title, "year": x.year, "poster_url": x.poster_url, "include": x.include,
            "added_at": iso(x.added_at), "state": state, "counts": counts, "total": sum(counts.values()),
            "progress": round(sum(r.progress for r in active) / len(active)) if active else None,
            "check_lines": sum(r.flagged_lines for r in check), "check_id": min((r.id for r in check), default=None),
        })

    for m in (await session.execute(select(Movie).order_by(Movie.sort_title))).scalars():
        reqs = movie_reqs.get(m.id, {})
        state = _wall_state(m, services, reqs)
        need["movies"] += state == "need" and m.include
        add("movie", m, {state: 1}, list(reqs.values()))

    seasons_off = set((await session.execute(select(Season.id).where(Season.include.is_(False)))).scalars())
    by_show: dict[int, tuple[dict[str, int], list[TranslationRequest]]] = {}
    for e in (await session.execute(select(Episode))).scalars():
        counts, reqs = by_show.setdefault(e.show_id, ({}, []))
        mine = episode_reqs.get(e.id, {})
        state = _wall_state(e, services, mine)
        if state in ("need", "none", "wrong", "lost") and (not e.include or e.season_id in seasons_off):
            state = "off"
        counts[state] = counts.get(state, 0) + 1
        reqs += mine.values()
    for s in (await session.execute(select(Show).order_by(Show.sort_title))).scalars():
        counts, reqs = by_show.get(s.id, ({}, []))
        need["episodes"] += counts.get("need", 0) if s.include else 0
        add("show", s, counts, reqs)
    episodes = sum(sum(c.values()) for c, _ in by_show.values())
    items.sort(key=lambda i: i["title"].lower().removeprefix("the ").removeprefix("a "))
    return {
        "items": items, "need": need, "total": sum(i["kind"] == "movie" for i in items) + episodes,
        "connected": services.store.radarr_configured() or services.store.sonarr_configured() or services.folders.active,
        "syncing": any(services.tasks.is_running(n) for n in ("movies_sync", "shows_sync", "folders_sync")),
    }


# ============================================================================ movies
@router.get("/movies")
async def list_movies(
    q: str = "",
    filter: Filter = "all",
    sort: Literal["title", "added", "year"] = "title",
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=500),
    session: AsyncSession = Depends(get_db),
    services: Services = Depends(get_services),
):
    movies = list((await session.execute(select(Movie))).scalars())
    reqs = await _request_map(session, TranslationRequest.movie_id)
    ql = q.strip().lower()
    views = [movie_view(m, services.store, reqs.get(m.id)) for m in movies if not ql or ql in m.title.lower()]
    views = [v for v in views if _matches(v, filter)]
    keys = {
        "title": lambda v: (v["title"].lower(), v["year"] or 0),
        "added": lambda v: v["added_at"] or "",
        "year": lambda v: v["year"] or 0,
    }
    views.sort(key=keys[sort], reverse=sort != "title")
    start = (page - 1) * size
    return {"total": len(views), "page": page, "size": size, "items": views[start : start + size]}


async def _movie(session: AsyncSession, movie_id: int) -> Movie:
    m = await session.get(Movie, movie_id)
    if m is None:
        raise HTTPException(404, "movie not found")
    return m


@router.get("/movies/{movie_id}")
async def get_movie(movie_id: int, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    m = await _movie(session, movie_id)
    reqs = await _request_map(session, TranslationRequest.movie_id)
    history = (
        await session.execute(
            select(TranslationRequest).where(TranslationRequest.movie_id == m.id).order_by(TranslationRequest.id.desc()).limit(20)
        )
    ).scalars()
    from ..services.translator import request_summary

    return {**movie_view(m, services.store, reqs.get(m.id), full=True), "requests": [request_summary(r) for r in history]}


@router.patch("/movies/{movie_id}")
async def patch_movie(movie_id: int, body: IncludePatch, session: AsyncSession = Depends(get_db)):
    m = await _movie(session, movie_id)
    if body.include is not None:
        m.include = body.include
    if body.clear_delay:
        m.delay_hours = None
    elif body.delay_hours is not None:
        m.delay_hours = body.delay_hours
    await session.commit()
    return {"ok": True, "include": m.include, "delay_hours": m.delay_hours}


@router.post("/movies/{movie_id}/translate")
async def translate_movie(movie_id: int, body: TranslateBody, services: Services = Depends(get_services)):
    targets = _targets(body.target_lang)
    d = await services.automation.queue_movie(
        movie_id, "manual", respect_rules=False, targets=targets, allow_overwrite=body.overwrite,
        source_path=body.source_path, options=_options(body),
        context_level=body.context_level,
    )
    if d.reason == "not found":
        raise HTTPException(404, "movie not found")
    return _decision_message(d)


@router.post("/movies/{movie_id}/fix-direction")
async def fix_movie_direction(movie_id: int, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    owner = await session.get(Movie, movie_id, options=[selectinload(Movie.subtitles)])
    if owner is None:
        raise HTTPException(404, "movie not found")
    return await _fix_direction(services, owner)


@router.post("/movies/{movie_id}/delete-subtitle")
async def delete_movie_subtitle(
    movie_id: int, body: SubtitlePath, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services),
):
    owner = await session.get(Movie, movie_id, options=[selectinload(Movie.subtitles)])
    if owner is None:
        raise HTTPException(404, "movie not found")
    return await _delete_subtitle(services, owner, body.path)


@router.post("/movies/{movie_id}/rescan")
async def rescan_movie(movie_id: int, services: Services = Depends(get_services)):
    await services.library.rescan(movie_id=movie_id, force=True)
    return {"ok": True}


@router.post("/movies/{movie_id}/look")
async def look_at_movie(movie_id: int, services: Services = Depends(get_services)):
    """The page was opened: notice files that were added or deleted outside TransArr."""
    return {"changed": await services.library.look(movie_id=movie_id)}


@router.post("/shows/{show_id}/look")
async def look_at_show(show_id: int, services: Services = Depends(get_services)):
    return {"changed": await services.library.look(show_id=show_id)}


@router.post("/movies/bulk")
async def bulk_movies(body: BulkBody, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    if body.action in ("include", "exclude"):
        for m in (await session.execute(select(Movie).where(Movie.id.in_(body.ids)))).scalars():
            m.include = body.action == "include"
        await session.commit()
        return {"ok": True, "count": len(body.ids)}
    queued, skipped = 0, 0
    for mid in body.ids:
        if body.action == "rescan":
            await services.library.rescan(movie_id=mid)
            continue
        d = await services.automation.queue_movie(mid, "manual", respect_rules=False)
        queued += len(d.specs)
        skipped += 0 if d.specs else 1
    return {"ok": True, "queued": queued, "skipped": skipped}


def _targets(target: str | None) -> list[str] | None:
    if not target:
        return None
    code = languages.normalize(target)
    if not code:
        raise HTTPException(422, f"unknown language {target!r}")
    return [code]


# ============================================================================ shows
async def _show_rollups(session: AsyncSession, services: Services, show_ids: list[int] | None = None) -> dict[int, dict]:
    q = select(Episode)
    if show_ids is not None:
        q = q.where(Episode.show_id.in_(show_ids))
    eps = list((await session.execute(q)).scalars())
    seasons = {s.id: s for s in (await session.execute(select(Season))).scalars()}
    reqs = await _request_map(session, TranslationRequest.episode_id)
    out: dict[int, dict] = {}
    for e in eps:
        v = episode_view(e, services.store, reqs.get(e.id))
        r = out.setdefault(
            e.show_id,
            {"episodes": 0, "missing": 0, "translating": 0, "needs_review": 0, "no_source": 0, "file_missing": 0, "seasons": set()},
        )
        r["episodes"] += 1
        r["seasons"].add(e.season_number)
        season = seasons.get(e.season_id)
        included = e.include and (season.include if season else True)
        if _matches(v, "missing") and included:
            r["missing"] += 1
            if v["source"] is None:
                r["no_source"] += 1
        r["translating"] += _matches(v, "translating")
        r["needs_review"] += _matches(v, "needs_review")
        r["file_missing"] += v["file_missing"]
    for r in out.values():
        r["seasons"] = len(r["seasons"])
    return out


@router.get("/shows")
async def list_shows(
    q: str = "",
    filter: Filter = "all",
    sort: Literal["title", "added", "year"] = "title",
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=500),
    session: AsyncSession = Depends(get_db),
    services: Services = Depends(get_services),
):
    shows = list((await session.execute(select(Show))).scalars())
    rollups = await _show_rollups(session, services)
    empty = {"episodes": 0, "missing": 0, "translating": 0, "needs_review": 0, "no_source": 0, "file_missing": 0, "seasons": 0}
    ql = q.strip().lower()
    views = [show_view(s, rollups.get(s.id, empty)) for s in shows if not ql or ql in s.title.lower()]
    pred = {
        "missing": lambda v: v["missing"] > 0,
        "translating": lambda v: v["translating"] > 0,
        "needs_review": lambda v: v["needs_review"] > 0,
        "excluded": lambda v: not v["include"],
        "no_source": lambda v: v["no_source"] > 0,
        "file_missing": lambda v: v["file_missing"] > 0,
    }.get(filter, lambda v: True)
    views = [v for v in views if pred(v)]
    keys = {
        "title": lambda v: v["title"].lower(),
        "added": lambda v: v["added_at"] or "",
        "year": lambda v: v["year"] or 0,
    }
    views.sort(key=keys[sort], reverse=sort != "title")
    start = (page - 1) * size
    return {"total": len(views), "page": page, "size": size, "items": views[start : start + size]}


async def _show(session: AsyncSession, show_id: int) -> Show:
    s = await session.get(Show, show_id)
    if s is None:
        raise HTTPException(404, "show not found")
    return s


@router.get("/shows/{show_id}")
async def get_show(show_id: int, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    show = (
        await session.execute(select(Show).where(Show.id == show_id).options(selectinload(Show.seasons)))
    ).scalar_one_or_none()
    if show is None:
        raise HTTPException(404, "show not found")
    eps = list(
        (
            await session.execute(
                select(Episode).where(Episode.show_id == show.id).order_by(Episode.season_number, Episode.episode_number)
            )
        ).scalars()
    )
    reqs = await _request_map(session, TranslationRequest.episode_id)
    rollup = (await _show_rollups(session, services, [show.id])).get(show.id, {})
    seasons = []
    for season in show.seasons:
        season_eps = [episode_view(e, services.store, reqs.get(e.id)) for e in eps if e.season_id == season.id]
        seasons.append(
            {
                "id": season.id,
                "number": season.number,
                "monitored": season.monitored,
                "include": season.include,
                "missing": sum(1 for v in season_eps if _matches(v, "missing")),
                "episodes": season_eps,
            }
        )
    seasons.sort(key=lambda s: (s["number"] == 0, -s["number"]))  # newest season first, specials last
    return {**show_view(show, rollup), "seasons": seasons}


@router.patch("/shows/{show_id}")
async def patch_show(show_id: int, body: IncludePatch, session: AsyncSession = Depends(get_db)):
    s = await _show(session, show_id)
    if body.include is not None:
        s.include = body.include
    if body.clear_delay:
        s.delay_hours = None
    elif body.delay_hours is not None:
        s.delay_hours = body.delay_hours
    await session.commit()
    return {"ok": True, "include": s.include, "delay_hours": s.delay_hours}


@router.patch("/seasons/{season_id}")
async def patch_season(season_id: int, body: IncludePatch, session: AsyncSession = Depends(get_db)):
    s = await session.get(Season, season_id)
    if s is None:
        raise HTTPException(404, "season not found")
    if body.include is not None:
        s.include = body.include
    await session.commit()
    return {"ok": True, "include": s.include}


@router.patch("/episodes/{episode_id}")
async def patch_episode(episode_id: int, body: IncludePatch, session: AsyncSession = Depends(get_db)):
    e = await session.get(Episode, episode_id)
    if e is None:
        raise HTTPException(404, "episode not found")
    if body.include is not None:
        e.include = body.include
    await session.commit()
    return {"ok": True, "include": e.include}


@router.post("/episodes/{episode_id}/translate")
async def translate_episode(episode_id: int, body: TranslateBody, services: Services = Depends(get_services)):
    d = await services.automation.queue_episode(
        episode_id, "manual", respect_rules=False, targets=_targets(body.target_lang), allow_overwrite=body.overwrite,
        source_path=body.source_path, options=_options(body),
        context_level=body.context_level,
    )
    if d.reason == "not found":
        raise HTTPException(404, "episode not found")
    return _decision_message(d)


@router.post("/episodes/{episode_id}/fix-direction")
async def fix_episode_direction(episode_id: int, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    owner = await session.get(Episode, episode_id, options=[selectinload(Episode.subtitles)])
    if owner is None:
        raise HTTPException(404, "episode not found")
    return await _fix_direction(services, owner)


@router.post("/episodes/{episode_id}/delete-subtitle")
async def delete_episode_subtitle(
    episode_id: int, body: SubtitlePath, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services),
):
    owner = await session.get(Episode, episode_id, options=[selectinload(Episode.subtitles)])
    if owner is None:
        raise HTTPException(404, "episode not found")
    return await _delete_subtitle(services, owner, body.path)


@router.post("/episodes/{episode_id}/rescan")
async def rescan_episode(episode_id: int, services: Services = Depends(get_services)):
    await services.library.rescan(episode_id=episode_id, force=True)
    return {"ok": True}


class ScopeTranslate(BaseModel):
    target_lang: str | None = None


async def _translate_episodes(services: Services, episode_ids: list[int], target: str | None) -> dict:
    queued = skipped = 0
    for eid in episode_ids:
        d = await services.automation.queue_episode(eid, "manual", respect_rules=False, targets=_targets(target))
        queued += len(d.specs)
        skipped += 0 if d.specs else 1
    return {"queued": queued, "skipped": skipped}


@router.post("/shows/{show_id}/translate")
async def translate_show(
    show_id: int, body: ScopeTranslate, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)
):
    """Every episode (season and episode excludes are respected) that is missing a target."""
    await _show(session, show_id)
    rows = await session.execute(
        select(Episode.id).join(Season, Season.id == Episode.season_id).where(
            Episode.show_id == show_id, Episode.include.is_(True), Season.include.is_(True)
        )
    )
    return await _translate_episodes(services, [r[0] for r in rows], body.target_lang)


@router.post("/seasons/{season_id}/translate")
async def translate_season(
    season_id: int, body: ScopeTranslate, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)
):
    rows = await session.execute(select(Episode.id).where(Episode.season_id == season_id, Episode.include.is_(True)))
    return await _translate_episodes(services, [r[0] for r in rows], body.target_lang)


@router.post("/shows/bulk")
async def bulk_shows(body: BulkBody, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    if body.action in ("include", "exclude"):
        for s in (await session.execute(select(Show).where(Show.id.in_(body.ids)))).scalars():
            s.include = body.action == "include"
        await session.commit()
        return {"ok": True, "count": len(body.ids)}
    if body.action == "rescan":
        return {"ok": True, "queued": 0, "message": "use library sync"}
    rows = await session.execute(
        select(Episode.id).join(Season, Season.id == Episode.season_id).where(
            Episode.show_id.in_(body.ids), Episode.include.is_(True), Season.include.is_(True)
        )
    )
    return {"ok": True, **await _translate_episodes(services, [r[0] for r in rows], None)}


async def library_gaps(session: AsyncSession, services: Services) -> dict:
    """Dashboard counts: included items whose target subtitle is still missing."""
    movies = [movie_view(m, services.store) for m in (await session.execute(select(Movie))).scalars()]
    rollups = await _show_rollups(session, services)
    included = {r[0] for r in await session.execute(select(Show.id).where(Show.include.is_(True)))}
    return {
        "movies_missing": sum(1 for v in movies if v["include"] and _matches(v, "missing")),
        "episodes_missing": sum(r["missing"] for sid, r in rollups.items() if sid in included),
        "files_not_found": sum(v["file_missing"] for v in movies) + sum(r["file_missing"] for r in rollups.values()),
    }


# ============================================================================ sync
@router.post("/library/sync")
async def sync_library(services: Services = Depends(get_services)):
    names = [n for n, ok in (("movies_sync", services.store.radarr_configured()), ("shows_sync", services.store.sonarr_configured()),
                              ("folders_sync", services.folders.active)) if ok]
    started = [n for n in names if services.tasks.run_now(n)]
    return {"started": bool(started), "running": any(services.tasks.is_running(n) for n in names)}


class ConfirmRemoved(BaseModel):
    kind: Literal["movies", "shows", "folders"]


@router.post("/library/confirm-removed")
async def confirm_removed(body: ConfirmRemoved, services: Services = Depends(get_services)):
    """The user says the titles that vanished at once are really deleted."""
    lib = services.library
    if body.kind == "folders":
        found = await services.folders.look(confirm_removed=True)
        await services.store.update({"folders_held": []})
        await lib.journal.resolve("held:folders")
        return {"removed": found.removed, "message": found.message()}
    summary = await (lib.sync_movies(confirm_removed=True) if body.kind == "movies" else lib.sync_shows(confirm_removed=True))
    if summary.errors:
        raise HTTPException(502, "; ".join(summary.errors))
    await services.store.update({f"{body.kind}_held": []})
    await lib.journal.resolve(f"held:{body.kind}")
    return {"removed": summary.removed, "message": summary.message()}


# ============================================================================ leftovers
class RemoveLeftovers(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=5000)


@router.get("/leftovers")
async def list_leftovers(services: Services = Depends(get_services)):
    return await services.leftovers.listing()


@router.post("/leftovers/delete")
async def delete_leftovers(body: RemoveLeftovers, services: Services = Depends(get_services)):
    """Delete subtitles TransArr made for titles that are gone. Videos and other subtitles are never touched."""
    return await services.leftovers.remove(body.keys)


# ---------------------------------------------------------------- a subtitle made by a person turned up
class KeepBody(BaseModel):
    keep: Literal["human", "ours", "both"]


@router.get("/arrivals")
async def arrivals(
    movie_id: int | None = None, show_id: int | None = None,
    session: AsyncSession = Depends(get_db), services: Services = Depends(get_services),
):
    if not movie_id and not show_id:
        raise HTTPException(400, "Say which movie or show.")
    return await services.arrivals.open_for(session, movie_id=movie_id, show_id=show_id)


@router.post("/arrivals/{arrival_id}")
async def decide_arrival(arrival_id: int, body: KeepBody, services: Services = Depends(get_services)):
    try:
        r = await services.arrivals.decide(arrival_id, body.keep)
    except LookupError as e:
        raise HTTPException(404, "This was already settled.") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    await services.library.rescan(movie_id=r.movie_id, episode_id=r.episode_id)
    return {"ok": True, "keep": r.choice}


# ---------------------------------------------------------------- watching next first
@router.get("/watching")
async def watching(session: AsyncSession = Depends(get_db)):
    """What automation looked at first on its last run, and why."""
    import json

    from ..models import TaskState
    from ..services.automation import episode_title, movie_title

    state = await session.get(TaskState, "watching")
    data = json.loads(state.cursor_json or "{}") if state else {}
    out = []
    for t in data.get("titles", [])[:20]:
        kind, _, raw = t["key"].partition(":")
        if kind == "movie" and (m := await session.get(Movie, int(raw))):
            out.append({"title": movie_title(m), "href": f"/movie/{m.id}", "why": t["why"]})
        elif kind == "episode" and (e := await session.get(Episode, int(raw))) and (sh := await session.get(Show, e.show_id)):
            out.append({"title": episode_title(sh, e), "href": f"/show/{sh.id}", "why": t["why"]})
    return {"at": data.get("at"), "titles": out}
