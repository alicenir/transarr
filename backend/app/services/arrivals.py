"""A subtitle made by a person turns up after TransArr translated the title.

It can sit next to ours under another name (Movie.he.hi.srt, Movie.heb.srt), or be saved over ours (Bazarr writes
Movie.he.srt). A file of ours that a person edited is told apart from a different subtitle by its lines: an edit
keeps most of them.

Setting ``human_arrival``: off (do nothing), ask (report it and let the person choose on the title's page), or
human (keep theirs). Ours can always be written again from its lines, so nothing is lost either way. A file of
someone else's is never deleted: when ours is kept, theirs is moved to /config/set-aside.
"""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .. import languages
from ..config import get_settings
from ..models import Episode, HumanArrival, Movie, TranslationLine, TranslationRequest, WrittenFile
from ..settings_store import SettingsStore
from . import parser as P
from .events import bus
from .files import file_sha
from .journal import Journal, Problem

log = logging.getLogger(__name__)
_BIDI = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069\u061c]")
EDIT_SHARE = 0.5  # at least this share of our lines still there: a person edited ours


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def norm(text: str) -> str:
    return " ".join(P.strip_tags(_BIDI.sub("", text)).replace("\\N", " ").split()).lower()


def kept_share(ours: list[str], theirs: list[str]) -> float:
    """How many of our lines are still in the file."""
    mine = [norm(t) for t in ours if norm(t)]
    if not mine:
        return 1.0
    there = {norm(t) for t in theirs}
    return sum(1 for t in mine if t in there) / len(mine)


def _main_subtitle(path: str) -> bool:
    """Our usual file, not the two-language one or the forced one."""
    caption = P.parse_sidecar_name(Path(path).name, "").caption
    return caption in ("none", "sdh")


class ArrivalWatch:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore, translator):  # noqa: ANN001
        self.sessionmaker = sessionmaker
        self.store = store
        self.translator = translator
        self.journal = Journal(sessionmaker)

    # ------------------------------------------------------------------ finding them (during a scan)
    async def detect(self, session: AsyncSession, owner: Movie | Episode) -> int:
        """Look at one title after its subtitles were scanned. Adds rows; the caller commits."""
        if self.store["human_arrival"] == "off" or owner.file_missing:
            return 0
        is_movie = isinstance(owner, Movie)
        col = WrittenFile.movie_id if is_movie else WrittenFile.episode_id
        rows = list((await session.execute(select(WrittenFile).where(col == owner.id, WrittenFile.removed_at.is_(None)))).scalars())
        found = 0
        for row in rows:
            if not _main_subtitle(row.path):
                continue
            their = await self._theirs(session, owner, row)
            if their is None:
                continue
            path, overwritten = their
            sha = await asyncio.to_thread(file_sha, path) or ""
            seen = (await session.execute(
                select(HumanArrival.id).where(HumanArrival.their_path == path, HumanArrival.their_sha == sha)
            )).first()
            if seen:
                continue
            title = await self._title(session, owner)
            session.add(HumanArrival(
                movie_id=owner.id if is_movie else None, episode_id=None if is_movie else owner.id,
                show_id=None if is_movie else owner.show_id, title=title, target_lang=row.target_lang,
                our_path=row.path, their_path=path, their_sha=sha, overwritten=overwritten,
            ))
            found += 1
        return found

    async def _theirs(self, session: AsyncSession, owner: Movie | Episode, row: WrittenFile) -> tuple[str, bool] | None:
        """(their file, saved over ours) or None."""
        ours = Path(row.path)
        if not await asyncio.to_thread(ours.exists):
            return None
        now = await asyncio.to_thread(file_sha, row.path)
        if now and now != row.sha:
            if await self._edited(session, row.path):
                return None
            return row.path, True
        written = row.written_at if row.written_at.tzinfo else row.written_at.replace(tzinfo=timezone.utc)
        for s in owner.subtitles:
            if (s.kind == "sidecar" and not s.created_by_us and s.valid and s.path != row.path
                    and s.caption in ("none", "sdh") and languages.same_language(s.lang, row.target_lang)):
                try:
                    mtime = await asyncio.to_thread(lambda p=s.path: Path(p).stat().st_mtime)
                except OSError:
                    continue
                if datetime.fromtimestamp(mtime, timezone.utc) > written:  # came after ours, not before
                    return s.path, False
        return None

    async def _edited(self, session: AsyncSession, path: str) -> bool:
        req = (await session.execute(
            select(TranslationRequest).where(TranslationRequest.output_path == path).order_by(TranslationRequest.id.desc())
        )).scalars().first()
        if req is None:
            return False
        ours = list((await session.execute(
            select(TranslationLine.target).where(TranslationLine.request_id == req.id, TranslationLine.target.is_not(None))
        )).scalars())
        try:
            parsed = await asyncio.to_thread(P.parse_subtitle_file, path)
        except Exception:  # noqa: BLE001 - unreadable: certainly not our lines
            return False
        return kept_share(ours, [c.text for c in parsed.cues]) >= EDIT_SHARE

    async def _title(self, session: AsyncSession, owner: Movie | Episode) -> str:
        if isinstance(owner, Movie):
            return f"{owner.title} ({owner.year})" if owner.year else owner.title
        from .automation import episode_title
        from ..models import Show

        show = await session.get(Show, owner.show_id)
        return episode_title(show, owner) if show else owner.title or "Episode"

    # ------------------------------------------------------------------ after a scan
    async def handle_new(self) -> int:
        """Report new arrivals, or settle them when the setting says to keep theirs."""
        mode = self.store["human_arrival"]
        async with self.sessionmaker() as session:
            rows = list((await session.execute(select(HumanArrival).where(HumanArrival.handled.is_(False)))).scalars())
            for r in rows:
                r.handled = True
            await session.commit()
        for r in rows:
            name = languages.name(r.target_lang)
            if mode == "human":
                await self.decide(r.id, "human")
                await self.journal.note(f"{r.title}: kept the {name} subtitle made by a person",
                                        "TransArr's own is set aside and can be written again from its page.", "library")
            else:
                where = f"movie/{r.movie_id}" if r.movie_id else f"show/{r.show_id}"
                how = "It was saved over TransArr's file." if r.overwritten else "It sits next to TransArr's file."
                await self.journal.fail(Problem(
                    f"{r.title}: a {name} subtitle made by a person turned up",
                    f"{how} Open the title to keep one or both.", "title", where, r.their_path, f"arrival:{r.id}",
                ), "library")
        if rows:
            bus.publish("arrivals.changed", {})
        return len(rows)

    # ------------------------------------------------------------------ the person's choice
    async def decide(self, arrival_id: int, keep: str) -> HumanArrival:
        if keep not in ("human", "ours", "both"):
            raise ValueError("keep must be human, ours or both")
        async with self.sessionmaker() as session:
            r = await session.get(HumanArrival, arrival_id)
            if r is None or r.choice is not None:
                raise LookupError("already settled")
            if keep == "both" and r.overwritten:
                raise ValueError("Their subtitle was saved over ours, so only one of them can stay.")
            if keep == "human":
                await self._drop_ours(session, r)
            elif keep == "ours":
                await self._set_aside(r.their_path)
                await self._write_ours(session, r)
            r.choice, r.decided_at = keep, utcnow()
            await session.commit()
        await self.journal.resolve(f"arrival:{arrival_id}")
        bus.publish("arrivals.changed", {})
        return r

    async def _drop_ours(self, session: AsyncSession, r: HumanArrival) -> None:
        row = await session.get(WrittenFile, r.our_path)
        if row is None:
            return
        if not r.overwritten:
            unchanged = await asyncio.to_thread(file_sha, r.our_path) == row.sha
            if unchanged and Path(r.our_path).suffix.lower() in P.SUB_EXTS:
                await asyncio.to_thread(Path(r.our_path).unlink, True)
        await session.execute(delete(WrittenFile).where(WrittenFile.path == r.our_path))

    async def _set_aside(self, path: str) -> None:
        """Their file is not ours to delete: it goes to /config/set-aside."""
        src = Path(path)
        if not await asyncio.to_thread(src.exists):
            return
        folder = get_settings().config_dir / "set-aside"
        await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
        target = folder / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{src.name}"
        await asyncio.to_thread(shutil.move, src, target)
        log.info("set aside %s as %s", src, target)

    async def _write_ours(self, session: AsyncSession, r: HumanArrival) -> None:
        req = (await session.execute(
            select(TranslationRequest).where(TranslationRequest.output_path == r.our_path).order_by(TranslationRequest.id.desc())
        )).scalars().first()
        if req is not None:
            await self.translator.rewrite_output(session, req, replace=True)

    async def open_for(self, session: AsyncSession, *, movie_id: int | None = None, show_id: int | None = None) -> list[dict]:
        q = select(HumanArrival).where(HumanArrival.choice.is_(None))
        q = q.where(HumanArrival.movie_id == movie_id) if movie_id else q.where(HumanArrival.show_id == show_id)
        return [
            {"id": r.id, "title": r.title, "lang": r.target_lang, "ours": Path(r.our_path).name,
             "theirs": Path(r.their_path).name, "overwritten": r.overwritten, "found_at": r.found_at.isoformat()}
            for r in (await session.execute(q.order_by(HumanArrival.id))).scalars()
        ]
