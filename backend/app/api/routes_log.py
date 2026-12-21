"""The log: failures in plain words with a fix, everything else that happened, and a copy for bug reports."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import __version__
from ..deps import Authed, get_db
from ..models import LogEntry
from ..services.events import bus, log_buffer
from ..services.journal import Journal, entry_view

router = APIRouter(prefix="/api/log", tags=["log"], dependencies=[Authed])


@router.get("")
async def entries(
    failures: bool = False, q: str = "", limit: int = Query(200, ge=1, le=1000), session: AsyncSession = Depends(get_db)
):
    query = select(LogEntry).order_by(LogEntry.time.desc(), LogEntry.id.desc()).limit(limit)
    if failures:
        query = query.where(LogEntry.failure.is_(True))
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.where(or_(LogEntry.title.ilike(like), LogEntry.hint.ilike(like), LogEntry.detail.ilike(like)))
    rows = (await session.execute(query)).scalars()
    return {"open_failures": await Journal.open_failures(session), "items": [entry_view(e) for e in rows]}


@router.post("/{entry_id}/resolve")
async def resolve(entry_id: int, session: AsyncSession = Depends(get_db)):
    e = await session.get(LogEntry, entry_id)
    if e is None:
        raise HTTPException(404, "entry not found")
    e.resolved = True
    await session.commit()
    left = await Journal.open_failures(session)
    bus.publish("log.resolved", {"open_failures": left})
    return {"open_failures": left}


@router.get("/export", response_class=PlainTextResponse)
async def export(session: AsyncSession = Depends(get_db)):
    """Everything useful for a bug report. Keys and passwords are already taken out when entries are stored."""
    rows = (await session.execute(select(LogEntry).order_by(LogEntry.time.desc(), LogEntry.id.desc()).limit(300))).scalars()
    out = [f"TransArr {__version__}, {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC", ""]
    for e in rows:
        mark = "FAILED " if e.failure and not e.resolved else "solved " if e.failure else ""
        out.append(f"{e.time:%Y-%m-%d %H:%M} {mark}{e.title}" + (f" | {e.hint}" if e.hint else ""))
        out += [f"    {ln}" for ln in (e.detail or "").splitlines()]
    out += ["", "Technical log since the last start", ""]
    out += [f"{r['time'][:19]} {r['level']} {r['source']}: {r['message']}" for r in list(log_buffer.records)[-400:]]
    return "\n".join(out)
