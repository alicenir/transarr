"""The numbers behind the Stats page: how much of the library has a subtitle, and what translating cost.

Daily totals (``StatDaily``) and the per-model tally (``StatTally``) are kept for good; finished
requests are cleared after ``history_days``, so anything older than that comes from the tallies.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import Integer, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Episode, Movie, Show, StatDaily, StatTally, Subtitle, TranslationLine, TranslationRequest
from ..settings_store import SettingsStore
from .selection import missing_targets, pick_source

DONE = ("completed", "needs_review")
PERIODS = (7, 30, 90, 365, 0)  # 0 = all time


def _local_day(at: datetime | None) -> str:
    at = at or datetime.now(timezone.utc)
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone().strftime("%Y-%m-%d")


def _seconds(req: TranslationRequest) -> int:
    if not req.started_at or not req.completed_at:
        return 0
    a, b = (t if t.tzinfo else t.replace(tzinfo=timezone.utc) for t in (req.started_at, req.completed_at))
    return max(0, int((b - a).total_seconds()))


async def tally(session: AsyncSession, req: TranslationRequest, lines: int, flagged: int, reused: int, cost: float) -> None:
    """Count one finished translation under its day, model and how it was started."""
    key = (_local_day(req.completed_at), req.model or "", req.trigger or "manual")
    row = await session.get(StatTally, key)
    if row is None:
        row = StatTally(date=key[0], model=key[1], trigger=key[2], files=0, lines=0, flagged=0, reused=0, timed=0,
                        seconds=0, cost_usd=0.0)
        session.add(row)
    row.files += 1
    row.lines += lines
    row.flagged += flagged
    row.reused += reused
    row.timed += 1 if json.loads(req.options_json or "{}").get("moved") else 0
    row.seconds += _seconds(req)
    row.cost_usd = round(row.cost_usd + cost, 6)


async def backfill(session: AsyncSession) -> int:
    """Fill the tally once from the history that is still there (it started after translations did)."""
    if (await session.execute(select(func.count()).select_from(StatTally))).scalar():
        return 0
    reqs = list((await session.execute(select(TranslationRequest).where(TranslationRequest.status.in_(DONE)))).scalars())
    for r in reqs:
        await tally(session, r, r.done_lines, r.flagged_lines, 0, r.cost_usd or 0.0)
        await session.flush()
    await session.commit()
    return len(reqs)


# ---------------------------------------------------------------------------- the library
def _coverage(owners: list[Movie] | list[Episode], store: SettingsStore) -> dict:
    """ours = a subtitle TransArr wrote; theirs = downloaded or made by someone; missing; cant = nothing to translate from."""
    targets = store["target_languages"]
    out = {"total": 0, "ours": 0, "theirs": 0, "missing": 0, "cant": 0}
    for o in owners:
        out["total"] += 1
        if not missing_targets(o.subtitles, targets, store["first_target_only"], store["count_embedded_targets"]):
            ours = any(s.created_by_us and s.lang in targets for s in o.subtitles)
            out["ours" if ours else "theirs"] += 1
        elif not o.file_path or o.file_missing or pick_source(
            o.subtitles, store["source_languages"], targets, store["prefer_non_sdh_source"], store["use_embedded_subtitles"]
        ) is None:
            out["cant"] += 1
        else:
            out["missing"] += 1
    return out


async def _languages(session: AsyncSession) -> list[dict]:
    rows = await session.execute(
        select(Subtitle.lang, func.count(), func.sum(cast(Subtitle.created_by_us, Integer)))
        .where(Subtitle.kind != "image", Subtitle.lang.is_not(None), Subtitle.valid.is_(True))
        .group_by(Subtitle.lang).order_by(func.count().desc())
    )
    return [{"lang": lang, "files": n, "ours": int(ours or 0)} for lang, n, ours in rows]


# ---------------------------------------------------------------------------- activity
def _buckets(start: date, end: date, days: int) -> tuple[str, list[str]]:
    """Daily up to 90 days, weekly for a year, monthly for all time."""
    if days and days <= 90:
        return "day", [(start + timedelta(d)).isoformat() for d in range((end - start).days + 1)]
    if days:
        first = start - timedelta(start.weekday())
        return "week", [(first + timedelta(w * 7)).isoformat() for w in range((end - first).days // 7 + 1)]
    out, d = [], start.replace(day=1)
    while d <= end:
        out.append(d.isoformat())
        d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return "month", out


def _bucket_of(day: str, unit: str) -> str:
    d = date.fromisoformat(day)
    if unit == "week":
        return (d - timedelta(d.weekday())).isoformat()
    if unit == "month":
        return d.replace(day=1).isoformat()
    return day


async def _sums(session: AsyncSession, start: str | None, end: str) -> dict:
    q = select(func.coalesce(func.sum(StatDaily.files), 0), func.coalesce(func.sum(StatDaily.lines), 0),
               func.coalesce(func.sum(StatDaily.characters), 0), func.coalesce(func.sum(StatDaily.cost_usd), 0.0)).where(
        StatDaily.date <= end)
    if start:
        q = q.where(StatDaily.date >= start)
    files, lines, chars, cost = (await session.execute(q)).one()
    return {"titles": int(files), "lines": int(lines), "characters": int(chars), "cost_usd": round(float(cost), 4)}


async def dashboard(session: AsyncSession, store: SettingsStore, days: int) -> dict:
    days = days if days in PERIODS else 30
    today = datetime.now().astimezone().date()
    first_day = (await session.execute(select(func.min(StatDaily.date)))).scalar()
    start = today - timedelta(days - 1) if days else date.fromisoformat(first_day) if first_day else today
    s_start, s_end = start.isoformat(), today.isoformat()

    totals = await _sums(session, s_start if days else None, s_end)
    previous = await _sums(session, (start - timedelta(days)).isoformat(), (start - timedelta(1)).isoformat()) if days else None

    unit, keys = _buckets(start, today, days)
    series = {k: {"date": k, "titles": 0, "lines": 0, "cost_usd": 0.0} for k in keys}
    for r in (await session.execute(select(StatDaily).where(StatDaily.date >= s_start, StatDaily.date <= s_end))).scalars():
        b = series.get(_bucket_of(r.date, unit))
        if b is not None:
            b["titles"] += r.files
            b["lines"] += r.lines
            b["cost_usd"] = round(b["cost_usd"] + r.cost_usd, 4)

    tallies = list((await session.execute(select(StatTally).where(StatTally.date >= s_start, StatTally.date <= s_end))).scalars())
    models: dict[str, dict] = defaultdict(lambda: {"titles": 0, "lines": 0, "flagged": 0, "seconds": 0, "cost_usd": 0.0})
    triggers: dict[str, int] = defaultdict(int)
    quality = {"titles": 0, "lines": 0, "flagged": 0, "reused": 0, "timed": 0, "seconds": 0}
    for t in tallies:
        m = models[t.model]
        m["titles"] += t.files
        m["lines"] += t.lines
        m["flagged"] += t.flagged
        m["seconds"] += t.seconds
        m["cost_usd"] = round(m["cost_usd"] + t.cost_usd, 4)
        triggers[t.trigger] += t.files
        for k in ("lines", "flagged", "reused", "timed", "seconds"):
            quality[k] += getattr(t, k)
        quality["titles"] += t.files

    movies = list((await session.execute(select(Movie))).scalars())
    episodes = list((await session.execute(select(Episode))).scalars())
    check = (await session.execute(
        select(func.count(), func.coalesce(func.sum(TranslationRequest.flagged_lines), 0))
        .where(TranslationRequest.status == "needs_review")
    )).one()
    edited = (await session.execute(
        select(func.count()).select_from(TranslationLine).join(TranslationRequest)
        .where(TranslationLine.status == "edited", TranslationRequest.completed_at >= datetime.combine(start, datetime.min.time()))
    )).scalar()

    recent = list((await session.execute(
        select(TranslationRequest).where(TranslationRequest.status.in_(DONE))
        .order_by(TranslationRequest.completed_at.desc()).limit(12)
    )).scalars())
    posters = await _posters(session, recent)

    return {
        "days": days,
        "start": s_start,
        "unit": unit,
        "target_languages": store["target_languages"],
        "coverage": {"movies": _coverage(movies, store), "episodes": _coverage(episodes, store)},
        "totals": totals,
        "previous": previous,
        "series": list(series.values()),
        "models": sorted(({"model": k, **v} for k, v in models.items()), key=lambda m: (-m["titles"], m["model"])),
        "triggers": dict(triggers),
        "quality": {**quality, "edited": int(edited or 0)},
        "to_check": {"titles": int(check[0]), "lines": int(check[1])},
        "languages": await _languages(session),
        "recent": [
            {"id": r.id, "title": r.title, "kind": r.media_type, "status": r.status, "lines": r.done_lines,
             "flagged": r.flagged_lines, "cost_usd": round(r.cost_usd or 0, 4), "model": r.model,
             "completed_at": r.completed_at.isoformat() if r.completed_at else None, **posters[r.id],
             "movie_id": r.movie_id}
            for r in recent
        ],
    }


async def _posters(session: AsyncSession, reqs: list[TranslationRequest]) -> dict[int, dict]:
    movies = {r.movie_id for r in reqs if r.movie_id}
    episodes = {r.episode_id for r in reqs if r.episode_id}
    mp = dict((await session.execute(select(Movie.id, Movie.poster_url).where(Movie.id.in_(movies)))).all()) if movies else {}
    ep = {
        eid: (sid, url) for eid, sid, url in await session.execute(
            select(Episode.id, Show.id, Show.poster_url).join(Show, Show.id == Episode.show_id).where(Episode.id.in_(episodes))
        )
    } if episodes else {}
    return {
        r.id: {
            "poster_url": mp.get(r.movie_id) if r.movie_id else ep.get(r.episode_id, (None, None))[1],
            "show_id": ep.get(r.episode_id, (None, None))[0] if r.episode_id else None,
        }
        for r in reqs
    }
