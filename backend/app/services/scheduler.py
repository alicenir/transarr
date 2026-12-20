"""Periodic Radarr/Sonarr sync. Each instance syncs every sync_interval_minutes; the per-instance
lock inside EligibilityService prevents a scheduled run overlapping a manual/webhook run."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from ..models import ArrInstance
from .eligibility import EligibilityService

log = logging.getLogger(__name__)


def is_due(inst: ArrInstance, now: datetime) -> bool:
    if not inst.enabled or inst.kind == "bazarr":
        return False
    if inst.last_synced_at is None:
        return True
    last = inst.last_synced_at
    if last.tzinfo is None:  # SQLite returns naive datetimes
        last = last.replace(tzinfo=timezone.utc)
    return now - last >= timedelta(minutes=inst.sync_interval_minutes)


class SyncScheduler:
    def __init__(self, sessionmaker, eligibility: EligibilityService, tick_seconds: int = 60):  # noqa: ANN001
        self.sessionmaker = sessionmaker
        self.eligibility = eligibility
        self.tick = tick_seconds
        self._task: asyncio.Task | None = None

    async def run_due(self) -> list[int]:
        now = datetime.now(timezone.utc)
        async with self.sessionmaker() as session:
            insts = list((await session.execute(select(ArrInstance))).scalars())
        due = [i.id for i in insts if is_due(i, now)]
        for iid in due:
            if self.eligibility.lock_for(iid).locked():
                continue
            try:
                await self.eligibility.sync_instance(iid, trigger="schedule")
            except Exception:  # noqa: BLE001
                log.exception("scheduled sync of instance %s failed", iid)
        return due

    async def _loop(self) -> None:
        await asyncio.sleep(15)  # let startup settle
        while True:
            try:
                await self.run_due()
            except Exception:  # noqa: BLE001
                log.exception("scheduler tick failed")
            await asyncio.sleep(self.tick)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
