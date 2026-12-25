"""Correct the timing of translated files a person points at, one after the other, also when their history is gone.

A finished translation that is still in the history is corrected line by line, so it can be put back there. Any other
file is compared through the subtitle it was made from, kept (undo.py), and written again. Free, no AI.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .. import languages
from ..models import Episode, KeptFile, Movie, Show, Subtitle, TranslationRequest
from ..settings_store import SettingsStore
from . import align, files
from . import parser as P
from .automation import episode_title, movie_title
from .events import bus
from .translator import ACTIVE, Translator, timing_view

log = logging.getLogger(__name__)
Owner = tuple[int | None, int | None]  # movie, episode


class Retimer:
    def __init__(
        self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore, translator: Translator,
        notify: Callable[[int | None, int | None], Awaitable[None]],
    ):
        self.sessionmaker = sessionmaker
        self.store = store
        self.translator = translator
        self.notify = notify
        self.busy: dict[str, asyncio.Task] = {}
        self._one = asyncio.Lock()  # each reads a whole video: not two at once

    async def find(self, movie_ids: list[int], episode_ids: list[int]) -> list[tuple[str, Owner]]:
        """The translated SubRip files of these titles that nothing is working on."""
        async with self.sessionmaker() as session:
            q = select(Subtitle).where(
                Subtitle.movie_id.in_(movie_ids) if movie_ids else Subtitle.episode_id.in_(episode_ids),
                Subtitle.kind == "sidecar", Subtitle.caption.not_in(("forced", "dual"))).order_by(Subtitle.episode_id, Subtitle.path)
            subs = [s for s in (await session.execute(q)).scalars() if s.path.lower().endswith(".srt")
                    and any(languages.same_language(s.lang, t) for t in self.store["target_languages"])]
            active = set((await session.execute(
                select(TranslationRequest.output_path).where(TranslationRequest.status.in_(ACTIVE)))).scalars())
        return [(s.path, (s.movie_id, s.episode_id)) for s in subs if s.path not in active]

    def start(self, found: list[tuple[str, Owner]]) -> int:
        """Correct these files in the background. The answer of each follows as a ``timing.match`` event."""
        new = [(p, o) for p, o in found if p not in self.busy]
        for path, owner in new:
            self.busy[path] = asyncio.create_task(self._run(path, owner))
        return len(new)

    async def stop(self) -> None:
        tasks = list(self.busy.values())
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self, path: str, owner: Owner) -> None:
        answer = {"ok": False, "changed": False, "text": "Something went wrong. The Log has more.", "title": Path(path).name}
        try:
            async with self._one:
                answer |= await self.correct(path, owner)
        except OSError as e:
            log.warning("could not correct the timing of a file: %s", e)
            answer["text"] = "The file or its video can't be read or written. Check that TransArr may write to the media folder."
        except Exception:
            log.exception("could not correct the timing of a file")
        finally:
            self.busy.pop(path, None)
        bus.publish("timing.match", {"path": path, "movie_id": owner[0], "episode_id": owner[1], **answer})
        await self.translator.journal.note(
            f"{answer['title']}: " + ("the timing was corrected" if answer["changed"] else "the timing fits" if answer["ok"]
                                      else "the timing could not be corrected"), answer["text"], "library")

    async def correct(self, path: str, owner: Owner) -> dict:
        movie_id, episode_id = owner
        async with self.sessionmaker() as session:
            row = await session.get(Movie, movie_id) if movie_id else await session.get(Episode, episode_id)
            if row is None or row.file_missing or not row.file_path:
                return {"text": "The video isn't there. Sync the library, then try again."}
            video, lang = row.file_path, None
            if movie_id:
                title = movie_title(row)
            else:
                show = await session.get(Show, row.show_id)
                title = episode_title(show, row) if show else row.title or "Episode"
            subs = list((await session.execute(select(Subtitle).where(
                Subtitle.movie_id == movie_id if movie_id else Subtitle.episode_id == episode_id, Subtitle.kind == "sidecar"))).scalars())
            lang = next((s.lang for s in subs if s.path == path), None)
            q = select(TranslationRequest).where(TranslationRequest.output_path == path).order_by(TranslationRequest.id.desc())
            req = (await session.execute(q)).scalars().first()
            if req is not None and req.status in ACTIVE:
                return {"title": title, "text": "This title is being translated. Wait until it has finished."}
            known = req is not None and req.status in ("completed", "needs_review") and not await files.is_foreign(session, path)
            rid = req.id if known else None
        if rid is not None:
            return {"title": title, "request_id": rid, **await self._known(rid, video)}
        return {"title": title, **await self._file(path, title, lang, owner, video, subs)}

    async def _known(self, rid: int, video: str) -> dict:
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, rid)
            req.video_path = video
            await session.commit()
        await self.translator.check_timing_now(rid)
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, rid)
            found = timing_view(req) or {"state": "unknown", "text": ""}
            if found["state"] != "off":
                return {"ok": found["state"] == "ok", "text": found["text"]}
            saved = await self.translator.move_lines(session, req)
        if not saved:
            return {"text": "Something else changed this file, so it was left alone."}
        await self.notify(req.movie_id, req.episode_id)
        return {"ok": True, "changed": True, "text": f"{found['text']} Corrected."}

    async def _file(self, path: str, title: str, lang: str | None, owner: Owner, video: str, subs: list[Subtitle]) -> dict:
        cues = (await asyncio.to_thread(P.parse_subtitle_file, path)).cues
        lines = [(c.start_ms, c.end_ms, c.text) for c in cues]
        same, source_lang = lines, None  # its own words, unless a source with the same times is there
        for s in subs:
            if s.path == path or s.caption in ("forced", "dual") or not s.lang or s.created_by_us or languages.same_language(s.lang, lang):
                continue
            try:
                source = (await asyncio.to_thread(P.parse_subtitle_file, s.path)).cues
            except (OSError, ValueError):
                continue
            borrowed = align.borrow(lines, [(c.start_ms, c.end_ms, c.text) for c in source])
            if borrowed:
                same, source_lang = borrowed, s.lang
                break
        if source_lang is None:  # corrected before, or made from the track: then it has the times of that one
            for code in self.store["source_languages"]:
                track = await self.translator.track_lines(video, *owner, code)
                if track and (borrowed := align.borrow(lines, track)):
                    same, source_lang = borrowed, code
                    break
        found, _ = await self.translator.compare_timing(video, same, *owner, source_lang)
        if found.state != "off":
            return {"ok": found.state == "ok", "text": found.text()}
        move = {"map": align.as_map(lines, found)} if isinstance(found, align.Fit) else found.view()
        if not await self.translator.fix_direction(path, title, lang, *owner, move):
            return {"ok": True, "text": found.text()}
        await self.notify(*owner)
        async with self.sessionmaker() as session:
            kept = (await session.execute(select(KeptFile.id).where(KeptFile.path == path).order_by(KeptFile.id.desc()))).scalars().first()
        return {"ok": True, "changed": True, "text": f"{found.text()} Corrected.", "kept_id": kept if self.store["undo_enabled"] else None}
