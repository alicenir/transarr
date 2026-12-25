"""The log people read: what happened, what failed and how to fix it, in plain words.

Entries are stored for 30 days, survive restarts and never contain keys or passwords. The technical
log lines of the process stay in ``events.LogBuffer``.
"""
from __future__ import annotations

import asyncio
import errno
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..config import redact
from ..models import LogEntry
from .events import bus

log = logging.getLogger(__name__)
KEEP_DAYS = 30


@dataclass
class Problem:
    """A failure in plain language, with the button that helps."""

    title: str
    hint: str
    action: str | None = None  # retry|services|connections|task|rescan|system
    action_ref: str | None = None
    detail: str | None = None
    key: str | None = None  # the same problem again updates its entry instead of adding one


def entry_view(e: LogEntry) -> dict:
    return {
        "id": e.id, "time": e.time.isoformat(), "level": e.level, "source": e.source, "title": e.title, "hint": e.hint,
        "detail": e.detail, "failure": e.failure, "resolved": e.resolved, "action": e.action, "action_ref": e.action_ref,
    }


_listeners: list = []  # called with (Problem, source) for each new failure, e.g. to send a notification


def on_failure(listener) -> None:
    _listeners[:] = [listener]


class Journal:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]):
        self.sessionmaker = sessionmaker
        self._one = asyncio.Lock()  # two titles failing together are still one problem

    async def note(self, title: str, hint: str | None = None, source: str = "") -> None:
        """Something normal happened."""
        await self._store(LogEntry(title=redact(title), hint=redact(hint) or None, source=source, level="INFO"))

    async def fail(self, p: Problem, source: str = "") -> None:
        entry = LogEntry(
            title=redact(p.title), hint=redact(p.hint) or None, detail=redact(p.detail)[:4000] or None, source=source,
            level="ERROR", failure=True, action=p.action, action_ref=p.action_ref, dedupe_key=p.key,
        )
        if await self._store(entry):
            for listener in _listeners:
                try:
                    listener(p, source)
                except Exception:  # noqa: BLE001
                    log.exception("failure listener broke")

    async def _store(self, entry: LogEntry) -> bool:
        """True when this is news: not the same problem again while it is still open."""
        new = True
        try:
            async with self._one, self.sessionmaker() as session:
                if entry.failure and entry.dedupe_key:
                    old = (
                        await session.execute(
                            select(LogEntry).where(LogEntry.dedupe_key == entry.dedupe_key, LogEntry.resolved.is_(False))
                        )
                    ).scalars().first()
                    if old is not None:
                        new = False
                        for field in ("title", "hint", "detail", "action", "action_ref"):
                            setattr(old, field, getattr(entry, field))
                        old.time = datetime.now(timezone.utc)
                        entry = old
                session.add(entry)
                await session.commit()
                await session.refresh(entry)
                bus.publish("log.entry", {**entry_view(entry), "open_failures": await self.open_failures(session)})
        except Exception:  # noqa: BLE001 - logging must never break the work it describes
            log.exception("could not write to the log")
        return new

    async def resolve(self, *keys: str) -> None:
        """The problem is gone (or someone is on it)."""
        async with self.sessionmaker() as session:
            changed = await session.execute(
                update(LogEntry).where(LogEntry.dedupe_key.in_(keys), LogEntry.resolved.is_(False)).values(resolved=True)
            )
            if changed.rowcount:  # type: ignore[attr-defined]
                await session.commit()
                bus.publish("log.resolved", {"open_failures": await self.open_failures(session)})

    @staticmethod
    async def open_failures(session: AsyncSession) -> int:
        q = select(func.count()).where(LogEntry.failure.is_(True), LogEntry.resolved.is_(False))
        return int((await session.execute(q)).scalar() or 0)

    async def prune(self) -> int:
        async with self.sessionmaker() as session:
            limit = datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)
            gone = await session.execute(delete(LogEntry).where(LogEntry.time < limit))
            await session.commit()
            return int(gone.rowcount or 0)  # type: ignore[attr-defined]


# ============================================================================ wording
def service_problem(name: str, service_id: int | None, status: int | None, detail: str, still_working: bool) -> Problem:
    """Why an AI service did not answer."""
    after = " Your other service is still translating." if still_working else ""
    key = f"service:{service_id}"
    if status in (401, 403) or (status == 400 and "api key" in detail.lower()):
        return Problem(f"{name} did not accept your key", f"Add a new key for it in Settings.{after}", "services",
                       str(service_id), detail, key)
    if status == 402 or "credit balance" in detail.lower() or "insufficient_quota" in detail:
        return Problem(f"{name} has no credit left", f"Add credit at the service, then try again.{after}", "services",
                       str(service_id), detail, key)
    if status == 404:
        return Problem(f"{name} doesn't know this model", f"Pick another model for it in Settings.{after}", "services",
                       str(service_id), detail, key)
    if status == 429:
        return Problem(f"{name} is asking us to slow down", f"You reached its limit. Wait a while, then try again.{after}",
                       "services", str(service_id), detail, key)
    return Problem(f"{name} did not answer", f"It may be down, or the address is wrong. Try again later.{after}", "services",
                   str(service_id), detail, key)


def request_problem(title: str, request_id: int, error: BaseException, lines_done: int = 0) -> Problem:
    """Why one movie or episode did not get its subtitle."""
    detail = f"{type(error).__name__}: {error}"
    key, ref = f"request:{request_id}", str(request_id)
    if isinstance(error, OSError) and error.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
        if lines_done:
            detail += f"\nAll {lines_done:,} lines are translated and waiting to be saved."
        return Problem(f"{title} was not saved", "TransArr can read this folder but not write to it. Allow writing, then try again.",
                       "retry", ref, detail, key)
    if isinstance(error, OSError) and error.errno == errno.ENOSPC:
        return Problem(f"{title} was not saved", "The disk is full. Make some room, then try again.", "retry", ref, detail, key)
    if isinstance(error, FileNotFoundError):
        return Problem(f"{title}: the subtitle to translate is gone",
                       "It was moved or deleted since the last sync. Sync the library, then try again.", "retry", ref, detail, key)
    if isinstance(error, OSError):
        return Problem(f"{title} could not be read or saved", "The media folder did not answer. Check that your NAS is on, then try again.",
                       "retry", ref, detail, key)
    return Problem(f"{title} was not translated", str(error), "retry", ref, detail, key)
