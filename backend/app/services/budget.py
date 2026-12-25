"""The monthly budget: what this month has cost, a warning before it runs out, and a stop when it has.

Off by default. With "automatic" only translations TransArr starts on its own (scheduled runs and webhooks)
wait for the next month; with "everything" the queue is paused too, and resumed on the first of the month.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..models import StatDaily, TaskState, TranslationRequest
from ..settings_store import SettingsStore
from .journal import Journal, Problem

log = logging.getLogger(__name__)
AUTOMATIC = ("automation", "webhook", "schedule", "watch")


def month_key(now: datetime | None = None) -> str:
    return (now or datetime.now().astimezone()).strftime("%Y-%m")


async def spent(session: AsyncSession, month: str | None = None) -> float:
    """Finished translations this month, plus what the ones running now have cost so far."""
    month = month or month_key()
    done = (await session.execute(
        select(func.coalesce(func.sum(StatDaily.cost_usd), 0.0)).where(StatDaily.date.like(f"{month}-%"))
    )).scalar()
    running = (await session.execute(
        select(func.coalesce(func.sum(TranslationRequest.cost_usd), 0.0)).where(TranslationRequest.status == "in_progress")
    )).scalar()
    return round(float(done or 0) + float(running or 0), 4)


@dataclass
class Budget:
    enabled: bool
    limit: float
    spent: float
    warn_pct: int
    stops: str  # automatic|everything

    @property
    def pct(self) -> float:
        return 100 * self.spent / self.limit if self.limit else 0.0

    @property
    def over(self) -> bool:
        return self.enabled and self.spent >= self.limit

    @property
    def near(self) -> bool:
        return self.enabled and self.pct >= self.warn_pct

    def blocks(self, trigger: str) -> bool:
        """Whether a new translation started this way has to wait for next month."""
        return self.over and (self.stops == "everything" or trigger in AUTOMATIC)

    def view(self) -> dict:
        return {"enabled": self.enabled, "limit": self.limit, "spent": self.spent, "pct": round(self.pct, 1),
                "warn_pct": self.warn_pct, "stops": self.stops, "near": self.near, "over": self.over, "month": month_key()}


def money(usd: float) -> str:
    return f"${usd:,.2f}"


class BudgetWatch:
    """Checks the budget after each translation and once a day."""

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore):
        self.sessionmaker = sessionmaker
        self.store = store
        self.journal = Journal(sessionmaker)
        self.warn: Callable[[Budget], None] | None = None  # sends the warning message (set by main)
        self.pause: Callable[[], Awaitable[None]] | None = None
        self.resume: Callable[[], Awaitable[None]] | None = None
        self.is_paused: Callable[[], bool] = lambda: False

    async def current(self, session: AsyncSession | None = None) -> Budget:
        s = self.store
        if session is None:
            async with self.sessionmaker() as session:
                return await self.current(session)
        return Budget(bool(s["budget_enabled"]), float(s["budget_usd"]), await spent(session),
                      int(s["budget_warn_pct"]), str(s["budget_stops"]))

    async def allows(self, trigger: str) -> bool:
        if not self.store["budget_enabled"]:
            return True
        return not (await self.current()).blocks(trigger)

    async def _state(self, session: AsyncSession) -> tuple[TaskState, dict]:
        row = await session.get(TaskState, "budget")
        if row is None:
            row = TaskState(name="budget")
            session.add(row)
        return row, json.loads(row.cursor_json or "{}")

    async def after_spend(self, *_: object) -> None:
        if not self.store["budget_enabled"]:
            return
        month = month_key()
        async with self.sessionmaker() as session:
            b = await self.current(session)
            row, st = await self._state(session)
            warn_now = b.near and not b.over and st.get("warned") != month
            reach_now = b.over and st.get("reached") != month
            if warn_now:
                st["warned"] = month
            if reach_now:
                st["warned"] = st["reached"] = month
                if b.stops == "everything" and not self.is_paused():
                    st["paused"] = month
            row.cursor_json = json.dumps(st)
            await session.commit()
        if warn_now and self.warn:
            self.warn(b)
        if reach_now:
            what = "The queue is paused" if b.stops == "everything" else "Automatic translation waits"
            await self.journal.fail(Problem(
                f"Monthly budget of {money(b.limit)} reached",
                f"{what} until next month. Raise the limit in Settings › Budget to go on now.",
                "budget", None, f"{money(b.spent)} spent this month", f"budget:{month}",
            ), "budget")
            if b.stops == "everything" and self.pause and not self.is_paused():
                await self.pause()

    async def new_month(self) -> str | None:
        """Once a day: if the budget paused the queue in an earlier month, start it again."""
        month = month_key()
        async with self.sessionmaker() as session:
            row, st = await self._state(session)
            paused = st.get("paused")
            if not paused or paused == month:
                return None
            st.pop("paused", None)
            row.cursor_json = json.dumps(st)
            await session.commit()
        if self.is_paused() and self.resume:
            await self.resume()
            await self.journal.note("A new month: the queue is running again", "It was paused by the monthly budget.", "budget")
            return "queue resumed for the new month"
        return None
