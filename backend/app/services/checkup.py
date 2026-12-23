"""Check the translated subtitles that are already in the library, whoever made them.

Free and without AI: is the punctuation on the wrong side, and (only when switched on, it takes a while) do the lines fit
the sound? Nothing is changed here; a person fixes what was found with one button. Files are read again only when they change.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .. import languages
from ..models import Episode, FileCheck, Movie, Show, Subtitle, TranslationRequest
from ..settings_store import SettingsStore
from . import files, sync
from . import parser as P
from .automation import episode_title, movie_title
from .events import bus
from .rtl_formatter import strip_bidi, typed_backwards
from .translator import ACTIVE, Translator

log = logging.getLogger(__name__)

TIMING_PER_RUN = 25  # listening takes up to a minute per title
_ENDS = re.compile(r"[.,!?:;…\-]$")

TEXT = {
    "backwards": "The full stops and question marks are typed on the wrong side.",
    "unmarked": "There are no direction marks, so some players put the full stop on the wrong side.",
}


def direction(lines: list[str]) -> str:
    """ok, backwards, or unmarked: punctuation at the ends of right-to-left lines, but nothing that says so to the player."""
    if typed_backwards(lines):
        return "backwards"
    ends = [ln for ln in lines if _ENDS.search(P.strip_markup(strip_bidi(ln)).strip())]
    marked = sum(1 for ln in ends if strip_bidi(ln) != ln)
    return "unmarked" if len(ends) >= 3 and marked * 10 < len(ends) else "ok"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Checkup:
    def __init__(
        self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore, translator: Translator,
        notify: Callable[[int | None, int | None], Awaitable[None]],
    ):
        self.sessionmaker = sessionmaker
        self.store = store
        self.translator = translator
        self.notify = notify
        self._busy = asyncio.Lock()
        self._telling: set[asyncio.Task] = set()

    def problem(self, r: FileCheck) -> str | None:
        """What is wrong with the file under today's settings: backwards, unmarked, off or cut."""
        if r.timing in ("off", "cut"):
            return r.timing
        mode = self.store["rtl_mode"]
        if r.direction == "backwards" and mode != "flipped":
            return "backwards"
        return "unmarked" if r.direction == "unmarked" and self.store["checkup_marks"] and mode in ("strong", "standard") else None

    # ------------------------------------------------------------------ looking
    async def run(self) -> str:
        before = await self._found()
        async with self._busy:
            read, listen = await self._look()
        heard = 0
        for path, video, stamp in listen[:TIMING_PER_RUN]:  # not under the lock: this can take many minutes
            if not self.store["checkup_timing"]:
                break
            await self._hear(path, video, stamp)
            heard += 1
        waiting = len(listen) - heard
        found = await self._found()
        bus.publish("checkup.changed", {"found": found})
        parts = [f"{read} new or changed {'file' if read == 1 else 'files'} read"]
        if self.store["checkup_timing"]:
            parts.append(f"{heard} compared with the sound" + (f", {waiting} to go" if waiting else ""))
        parts.append(f"{found} to fix" + (f", {found - before} new" if found > before else "") if found else "nothing to fix")
        return ", ".join(parts)

    async def _found(self) -> int:
        async with self.sessionmaker() as s:
            rows = (await s.execute(select(FileCheck).where(FileCheck.dismissed.is_(False)))).scalars()
            return sum(1 for r in rows if self.problem(r))

    async def _look(self) -> tuple[int, list[tuple[str, str, str]]]:
        """Read what is new or changed. Returns how many files, and which were never compared with the sound."""
        async with self.sessionmaker() as session:
            q = select(Subtitle).where(Subtitle.kind == "sidecar", Subtitle.lang.in_(self.store["target_languages"]), Subtitle.valid)
            subs = {s.path: s for s in (await session.execute(q)).scalars() if s.path.lower().endswith(".srt")}
            known = {r.path: r for r in (await session.execute(select(FileCheck))).scalars()}
            for path, r in known.items():
                if path not in subs:
                    await session.delete(r)
            await session.commit()
            read, listen = 0, []
            for path, sub in subs.items():
                owner = await session.get(Movie, sub.movie_id) if sub.movie_id else await session.get(Episode, sub.episode_id)
                if owner is None or owner.file_missing or not owner.file_path:
                    continue
                r = known.get(path)
                stamp = await asyncio.to_thread(_stamp, path, owner.file_size)
                if stamp is None:
                    continue
                if r is None or r.stamp != stamp:
                    try:
                        text = await asyncio.to_thread(lambda p=path: P.decode_subtitle_bytes(Path(p).read_bytes()))
                    except (OSError, ValueError):
                        continue
                    if isinstance(owner, Movie):
                        title = movie_title(owner)
                    else:
                        show = await session.get(Show, owner.show_id)
                        title = episode_title(show, owner) if show else owner.title or "Episode"
                    by_us = not await files.is_foreign(session, path)
                    r = r or FileCheck(path=path)
                    r.title, r.by_us = title, by_us
                    r.stamp, r.lang, r.movie_id, r.episode_id = stamp, sub.lang, sub.movie_id, sub.episode_id
                    r.direction = _direction(text, sub.lang or "")
                    r.timing, r.timing_json, r.dismissed, r.checked_at = None, None, False, utcnow()
                    session.add(r)
                    read += 1
                    await session.commit()  # each on its own: reading from a NAS must not hold the database
                if r.timing is None and not r.by_us:
                    listen.append((r.path, owner.file_path, stamp))
        return read, listen

    async def _hear(self, path: str, video: str, stamp: str) -> None:
        try:
            cues = (await asyncio.to_thread(P.parse_subtitle_file, path)).cues
            found = (await sync.check(video, [(c.start_ms, c.end_ms, c.text) for c in cues])).view()
        except Exception as e:  # one odd file must not stop the others; it is tried again when it changes
            log.warning("could not compare a subtitle with its sound: %s", type(e).__name__)
            found = {"state": "unknown"}
        async with self.sessionmaker() as session:
            r = await session.get(FileCheck, path)
            if r is not None and r.stamp == stamp:
                r.timing, r.timing_json = found["state"], json.dumps(found)
                await session.commit()

    # ------------------------------------------------------------------ what was found
    def _view(self, r: FileCheck, problem: str) -> dict:
        timing = json.loads(r.timing_json or "{}")
        return {
            "path": r.path, "title": r.title, "file": Path(r.path).name, "lang": r.lang, "problem": problem, "by_us": r.by_us,
            "text": TEXT.get(problem) or timing.get("text", ""), "fixable": problem != "cut",
            "movie_id": r.movie_id, "episode_id": r.episode_id,
        }

    async def listing(self) -> dict:
        async with self.sessionmaker() as session:
            rows = list((await session.execute(select(FileCheck).order_by(FileCheck.title))).scalars())
            shows = dict((await session.execute(
                select(Episode.id, Episode.show_id).where(Episode.id.in_([r.episode_id for r in rows if self.problem(r) and r.episode_id]))
            )).all())
        open_ = [(r, p) for r in rows if not r.dismissed and (p := self.problem(r))]
        return {
            "enabled": self.store["checkup_enabled"], "checked": len(rows), "timing": self.store["checkup_timing"],
            "waiting": sum(1 for r in rows if r.timing is None and not r.by_us) if self.store["checkup_timing"] else 0,
            "files": [{**self._view(r, p), "show_id": shows.get(r.episode_id)} for r, p in open_],
        }

    async def dismiss(self, path: str) -> bool:
        """The person says this file is fine. It comes up again only when the file changes."""
        async with self.sessionmaker() as session:
            r = await session.get(FileCheck, path)
            if r is None:
                return False
            r.dismissed = True
            await session.commit()
        return True

    # ------------------------------------------------------------------ fixing
    async def fix(self, paths: list[str]) -> dict:
        """Put right what can be put right in these files. Only files that were found and shown can be named."""
        fixed, failed, busy, owners = 0, 0, 0, set()
        async with self._busy:
            for path in paths:
                async with self.sessionmaker() as session:
                    r = await session.get(FileCheck, path)
                    problem = self.problem(r) if r else None
                    if r is None or r.dismissed or problem in (None, "cut"):
                        continue
                    q = select(TranslationRequest.id).where(
                        TranslationRequest.output_path == path, TranslationRequest.status.in_(ACTIVE))
                    if (await session.execute(q)).first():
                        busy += 1
                        continue
                    owner = await session.get(Movie, r.movie_id) if r.movie_id else await session.get(Episode, r.episode_id)
                    video = owner.file_size if owner else None
                if await asyncio.to_thread(_stamp, path, video) != r.stamp:
                    failed += 1  # another file is there now: look at it first
                    continue
                move = json.loads(r.timing_json) if problem == "off" and r.timing_json else None
                try:
                    done = await self.translator.fix_direction(path, r.title, r.lang, r.movie_id, r.episode_id, move)
                    text = await asyncio.to_thread(lambda p=path: P.decode_subtitle_bytes(Path(p).read_bytes()))
                    stamp = await asyncio.to_thread(_stamp, path, video)
                except OSError:
                    failed += 1
                    continue
                async with self.sessionmaker() as session:
                    r = await session.get(FileCheck, path)
                    r.stamp, r.direction = stamp or "", _direction(text, r.lang or "")
                    if move:
                        r.timing, r.timing_json = "ok", None
                    if self.problem(r):  # nothing more can be done here; don't offer the same fix for ever
                        r.dismissed = True
                    await session.commit()
                    if done:
                        fixed += 1
                        owners.add((r.movie_id, r.episode_id))
        if owners:
            t = asyncio.create_task(self._tell(sorted(owners, key=str)))
            self._telling.add(t)
            t.add_done_callback(self._telling.discard)
        bus.publish("checkup.changed", {"found": await self._found()})
        return {"fixed": fixed, "failed": failed, "busy": busy}

    async def _tell(self, owners: list[tuple[int | None, int | None]]) -> None:
        for movie_id, episode_id in owners:
            try:
                await self.notify(movie_id, episode_id)
            except Exception as e:
                log.warning("could not pass on a fixed subtitle: %s", type(e).__name__)


def _direction(text: str, lang: str) -> str:
    if not languages.is_rtl(lang):
        return "ok"
    lines = [ln for ln in text.replace("\r", "\n").split("\n") if "-->" not in ln and languages.script_ratio(ln, languages.script(lang)) > 0.5]
    return direction(lines)


def _stamp(path: str, video_size: int | None) -> str | None:
    try:
        st = Path(path).stat()
    except OSError:
        return None
    return f"{st.st_size}:{st.st_mtime_ns}:{video_size or 0}"
