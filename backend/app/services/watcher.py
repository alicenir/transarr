"""Folder watcher for libraries not managed by Radarr/Sonarr.

Polling (not inotify): media usually lives on SMB/NFS mounts where inotify events never fire.
A video is enqueued when it has a usable non-Hebrew source sidecar, has no valid Hebrew sidecar,
and its (mtime, size) has been stable across two scans (so half-copied files are ignored).
"""
from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable
from pathlib import Path

from .parser import VIDEO_EXTS, existing_hebrew_sub, pick_source_sidecar

log = logging.getLogger(__name__)

EnqueueFn = Callable[[Path], Awaitable[bool]]


class FolderWatcher:
    def __init__(self, paths: list[Path], interval_seconds: int, enqueue: EnqueueFn):
        self.paths = paths
        self.interval = max(30, interval_seconds)
        self.enqueue = enqueue
        self._seen: dict[str, tuple[float, int]] = {}
        self._done: set[str] = set()
        self._task: asyncio.Task | None = None

    def _iter_videos(self):
        for root in self.paths:
            if not root.exists():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() not in {"@eadir", "#recycle"}]
                for fn in filenames:
                    if Path(fn).suffix.lower() in VIDEO_EXTS and "sample" not in fn.lower():
                        yield Path(dirpath) / fn

    def scan_once(self) -> list[Path]:
        """Return videos ready to enqueue on this pass (pure filesystem work, run in a thread)."""
        ready: list[Path] = []
        for v in self._iter_videos():
            key = str(v)
            if key in self._done:
                continue
            try:
                st = v.stat()
            except OSError:
                continue
            sig = (st.st_mtime, st.st_size)
            prev = self._seen.get(key)
            self._seen[key] = sig
            if prev != sig:
                continue  # first sighting or still changing
            if existing_hebrew_sub(v) is not None:
                self._done.add(key)
                continue
            if pick_source_sidecar(v) is None:
                continue  # may get a sidecar later (Bazarr) -> keep watching
            ready.append(v)
        return ready

    async def run_once(self) -> int:
        ready = await asyncio.to_thread(self.scan_once)
        n = 0
        for v in ready:
            try:
                if await self.enqueue(v):
                    n += 1
                self._done.add(str(v))
            except Exception as e:  # noqa: BLE001
                log.warning("watcher failed to enqueue %s: %s", v, e)
        if n:
            log.info("watcher queued %d new file(s)", n)
        return n

    async def _loop(self) -> None:
        while True:
            try:
                await self.run_once()
            except Exception:  # noqa: BLE001
                log.exception("watcher pass failed")
            await asyncio.sleep(self.interval)

    def start(self) -> None:
        if self.paths and self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
