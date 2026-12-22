"""When Radarr or Sonarr replaces a video with a better copy, check that our subtitle still fits its sound.

Off by default. "check" only reports; "fix" also moves the lines when the whole subtitle is early, late or at another
frame rate (the usual cases after an upgrade); a subtitle that fits only in part is reported, never changed. Nothing is translated again and no AI is used. One title at a time,
in the background, so a library sync never waits for it.
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..models import Episode, Movie, TranslationRequest
from ..settings_store import SettingsStore
from . import files
from .journal import Journal, Problem

log = logging.getLogger(__name__)
FINISHED = ("completed", "needs_review")


def belongs(output_path: str, video_path: str | None) -> bool:
    """Our subtitle sits next to this video under its name (Movie.he.srt next to Movie.mkv)."""
    if not video_path:
        return False
    out, video = Path(output_path), Path(video_path)
    return out.parent == video.parent and out.name.startswith(video.stem + ".")


class UpgradeWatch:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore, translator):  # noqa: ANN001
        self.sessionmaker = sessionmaker
        self.store = store
        self.translator = translator
        self.journal = Journal(sessionmaker)
        self._queue: asyncio.Queue[tuple[str, int]] = asyncio.Queue()
        self._worker: asyncio.Task | None = None

    def upgraded(self, media_type: str, owner_id: int) -> None:
        if self.store["upgrade_check"] == "off":
            return
        self._queue.put_nowait((media_type, owner_id))
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._work())

    async def _work(self) -> None:
        while not self._queue.empty():
            media_type, owner_id = await self._queue.get()
            try:
                await self.recheck(media_type, owner_id)
            except Exception:  # noqa: BLE001 - one title never stops the rest
                log.exception("checking the timing after an upgrade failed")

    async def stop(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            await asyncio.gather(self._worker, return_exceptions=True)

    async def _ours(self, session: AsyncSession, media_type: str, owner_id: int) -> list[int]:
        owner = await session.get(Movie if media_type == "movie" else Episode, owner_id)
        if owner is None or owner.file_missing:
            return []
        col = TranslationRequest.movie_id if media_type == "movie" else TranslationRequest.episode_id
        rows = (await session.execute(
            select(TranslationRequest).where(col == owner_id, TranslationRequest.status.in_(FINISHED))
            .order_by(TranslationRequest.id.desc())
        )).scalars()
        latest: dict[str, TranslationRequest] = {}
        for r in rows:
            latest.setdefault(r.output_path, r)
        ids = []
        for r in latest.values():
            exists = await asyncio.to_thread(Path(r.output_path).exists)
            if exists and belongs(r.output_path, owner.file_path) and not await files.is_foreign(session, r.output_path):
                r.video_path = owner.file_path  # check against the new copy
                ids.append(r.id)
        await session.commit()
        return ids

    async def recheck(self, media_type: str, owner_id: int) -> list[str]:
        """Check each of our subtitles for this title; returns what happened, one word each."""
        mode = self.store["upgrade_check"]
        if mode == "off":
            return []
        async with self.sessionmaker() as session:
            ids = await self._ours(session, media_type, owner_id)
        out = []
        for rid in ids:
            await self.translator.check_timing_now(rid)
            async with self.sessionmaker() as session:
                req = await session.get(TranslationRequest, rid)
                timing = json.loads(req.options_json or "{}").get("timing") or {}
                state = timing.get("state", "unknown")
                if state == "ok":
                    out.append("fits")
                    await self.journal.note(f"{req.title}: the subtitle fits the new video", None, "library")
                elif state == "off" and mode == "fix":
                    moved = await self.translator.move_lines(session, req)
                    out.append("moved" if moved else "kept")
                    await self.journal.note(f"{req.title}: the new video needed new timing", timing.get("text", "") + " Corrected.", "library")
                elif state in ("off", "cut"):
                    out.append("reported")
                    await self.journal.fail(Problem(
                        f"{req.title}: the subtitle doesn't fit the new video",
                        timing.get("text", "") + " Open it to correct the timing, or translate it again.",
                        "check", str(req.id), None, f"upgrade:{req.id}",
                    ), "library")
                else:
                    out.append("unsure")
        return out
