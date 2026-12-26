"""Background tasks on cron schedules (from settings), with persisted state and run-now.

Tasks run in their own asyncio tasks, so a long library sync never blocks the translation workers.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from croniter import croniter
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..config import get_settings, redact
from ..models import AuthSession, TaskState, TranslationCache, TranslationRequest
from ..settings_store import SettingsStore
from . import undo
from .events import bus
from .journal import Journal, Problem

log = logging.getLogger(__name__)
SYNC_LEVEL = 1  # raise it when a library sync reads something new: the first start then syncs at once


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TaskFailed(RuntimeError):
    """A task could not do its work; carries the explanation for the log."""

    def __init__(self, problem: Problem):
        super().__init__(f"{problem.title}. {problem.hint}")
        self.problem = problem


@dataclass
class TaskDef:
    name: str
    title: str
    func: Callable[[], Awaitable[str]]  # returns a one-line result message
    schedule_key: str | None = None  # settings key holding the cron expression
    fixed_schedule: str | None = None
    every: timedelta | None = None  # this long after it last ran, whoever started it; at once when it never ran
    enabled: Callable[[], bool] = lambda: True
    quiet: bool = False  # don't note every scheduled run in the log
    at_first_start: bool = False  # don't wait for the schedule when it has never run


class TaskRunner:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore):
        self.sessionmaker = sessionmaker
        self.store = store
        self.journal = Journal(sessionmaker)
        self.tasks: dict[str, TaskDef] = {}
        self._running: dict[str, asyncio.Task] = {}
        self._loop_task: asyncio.Task | None = None
        self._next: dict[str, datetime] = {}
        self._last: dict[str, datetime] = {}  # when each was last started
        self._wake = asyncio.Event()

    def register(self, task: TaskDef) -> None:
        self.tasks[task.name] = task

    # ------------------------------------------------------------------ schedule
    def schedule_of(self, t: TaskDef) -> str | None:
        return self.store[t.schedule_key] if t.schedule_key else t.fixed_schedule

    def _compute_next(self) -> None:
        tz = datetime.now().astimezone().tzinfo
        now = datetime.now(tz)
        self._next = {}
        for t in self.tasks.values():
            expr = self.schedule_of(t)
            if t.every and t.enabled():
                last = self._last.get(t.name)
                self._next[t.name] = last + t.every if last else utcnow()
            elif expr and t.enabled():
                self._next[t.name] = croniter(expr, now).get_next(datetime).astimezone(timezone.utc)

    def reschedule(self) -> None:
        """A task was switched on or off by something else than a setting."""
        self._compute_next()
        self._wake.set()

    async def on_settings_change(self, changed: set[str]) -> None:
        keys = {t.schedule_key for t in self.tasks.values() if t.schedule_key} | {"automation_enabled", "checkup_enabled", "update_check"}
        if changed & keys:
            self.reschedule()

    async def _remember(self) -> None:
        async with self.sessionmaker() as s:
            for st in (await s.execute(select(TaskState).where(TaskState.last_run_at.is_not(None)))).scalars():
                at = st.last_run_at if st.last_run_at.tzinfo else st.last_run_at.replace(tzinfo=timezone.utc)
                self._last.setdefault(st.name, at)

    def run_if_older(self, name: str, age: timedelta) -> bool:
        """Start it when it is switched on and last ran at least this long ago."""
        last = self._last.get(name)
        if not self.tasks[name].enabled() or (last and utcnow() - last < age):
            return False
        return self.run_now(name, trigger="schedule")

    async def run_first(self) -> list[str]:
        """After an install or an update, run what has never run here instead of waiting hours for its turn."""
        async with self.sessionmaker() as s:
            seen = set((await s.execute(select(TaskState.name).where(TaskState.last_run_at.is_not(None)))).scalars())
        again = self.store["sync_level"] < SYNC_LEVEL
        names = [t.name for t in self.tasks.values() if t.at_first_start and (again or t.name not in seen) and t.enabled()]
        if again:
            await self.store.update({"sync_level": SYNC_LEVEL})
        for name in names:
            self.run_now(name, trigger="schedule")
        return names

    async def _loop(self) -> None:
        await self._remember()
        self._compute_next()
        await self.run_first()
        while True:
            now = utcnow()
            due = [n for n, at in self._next.items() if at <= now]
            for name in due:
                self.run_now(name, trigger="schedule")
            if due:
                self._compute_next()
            upcoming = min(self._next.values(), default=now + timedelta(minutes=5))
            delay = max(1.0, min(300.0, (upcoming - utcnow()).total_seconds()))
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass

    def start(self) -> None:
        if self._loop_task is None:
            self._loop_task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        tasks = [t for t in [self._loop_task, *self._running.values()] if t]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._loop_task = None
        self._running.clear()

    # ------------------------------------------------------------------ running
    def is_running(self, name: str) -> bool:
        return name in self._running

    def run_now(self, name: str, trigger: str = "manual") -> bool:
        if name not in self.tasks:
            raise KeyError(name)
        if name in self._running:
            return False
        self._last[name] = utcnow()
        if self.tasks[name].every and name in self._next:
            self._next[name] = self._last[name] + self.tasks[name].every
        task = asyncio.create_task(self._run(self.tasks[name], trigger))
        self._running[name] = task
        task.add_done_callback(lambda _t, n=name: self._running.pop(n, None))
        return True

    async def _run(self, t: TaskDef, trigger: str) -> None:
        t0 = time.monotonic()
        bus.publish("task.state", {"name": t.name, "status": "running", "message": f"started ({trigger})"})
        status, message = "ok", ""
        try:
            message = await t.func()
            await self.journal.resolve(f"task:{t.name}")
            if trigger == "manual" or not (t.quiet or message.lower().startswith("nothing")):
                await self.journal.note(t.title, message[:1].upper() + message[1:], "tasks")
        except asyncio.CancelledError:
            status, message = "cancelled", "stopped"
            raise
        except Exception as e:  # noqa: BLE001
            status, message = "error", redact(str(e))[:500]
            if isinstance(e, TaskFailed):
                problem = e.problem
            else:
                log.exception("task %s failed", t.name)
                problem = Problem(f"{t.title} did not finish", "Try again. If it keeps failing, the details say why.",
                                  "task", t.name, f"{type(e).__name__}: {e}")
            problem.key = f"task:{t.name}"
            await self.journal.fail(problem, "tasks")
        finally:
            ms = int((time.monotonic() - t0) * 1000)
            try:
                async with self.sessionmaker() as session:
                    st = await session.get(TaskState, t.name) or TaskState(name=t.name)
                    session.add(st)
                    st.last_run_at, st.last_status, st.last_message, st.last_duration_ms = utcnow(), status, message, ms
                    await session.commit()
            except Exception:  # noqa: BLE001
                log.exception("could not persist task state for %s", t.name)
            log.info("task %s: %s (%s, %d ms)", t.name, message, status, ms)
            bus.publish(
                "task.state",
                {"name": t.name, "status": status, "message": message, "last_run_at": utcnow().isoformat()},
            )

    async def describe(self) -> list[dict]:
        async with self.sessionmaker() as session:
            states = {s.name: s for s in (await session.execute(select(TaskState))).scalars()}
        out = []
        for t in self.tasks.values():
            st = states.get(t.name)
            nxt = self._next.get(t.name)
            out.append(
                {
                    "name": t.name,
                    "title": t.title,
                    "schedule": self.schedule_of(t),
                    "schedule_key": t.schedule_key,
                    "enabled": t.enabled(),
                    "running": self.is_running(t.name),
                    "next_run_at": nxt.isoformat() if nxt else None,
                    "last_run_at": st.last_run_at.isoformat() if st and st.last_run_at else None,
                    "last_status": st.last_status if st else None,
                    "last_message": st.last_message if st else None,
                    "last_duration_ms": st.last_duration_ms if st else None,
                }
            )
        return out


async def cleanup(sessionmaker: async_sessionmaker[AsyncSession], undo_days: int = 30) -> str:
    """Drop finished requests older than history_days, log entries older than 30 days, unused cache, old sessions."""
    logs = await Journal(sessionmaker).prune()
    days = get_settings().history_days
    cutoff = utcnow() - timedelta(days=days)
    async with sessionmaker() as session:
        r1 = await session.execute(
            delete(TranslationRequest).where(
                TranslationRequest.status.in_(("completed", "cancelled", "failed")),
                TranslationRequest.completed_at < cutoff,
            )
        )
        r2 = await session.execute(delete(TranslationCache).where(TranslationCache.created_at < utcnow() - timedelta(days=365)))
        r3 = await session.execute(delete(AuthSession).where(AuthSession.expires_at < utcnow()))
        await undo.prune(session, undo_days)
        await session.commit()
    total = (r1.rowcount or 0) + (r2.rowcount or 0) + (r3.rowcount or 0) + logs
    return f"{r1.rowcount} old translations and {logs} log entries cleared" if total else "nothing to clear"
