"""Subtitle files that were replaced, changed or deleted, kept for a while so a person can put them back.

The copies are in /config/kept. A copy is made before the file in the library is touched: when that fails, nothing changes.
"""
from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..config import get_settings
from ..models import HumanArrival, KeptFile, TranslationRequest, WrittenFile
from ..settings_store import SettingsStore
from . import files

log = logging.getLogger(__name__)


class CannotUndo(RuntimeError):
    """The message is written for people."""


def folder() -> Path:
    return get_settings().config_dir / "kept"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def write_bytes(path: str | Path, data: bytes) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".transarr-", suffix=p.suffix, dir=p.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


async def keep(
    session: AsyncSession, store: SettingsStore, path: str, action: str, *, title: str, lang: str,
    movie_id: int | None = None, episode_id: int | None = None,
) -> KeptFile | None:
    """Copy the file at ``path`` before it is ``replaced``, ``changed`` or ``deleted``. The caller commits.
    None = undo is off, or there is no file. A copy that can't be saved raises OSError."""
    if not store["undo_enabled"] or not await asyncio.to_thread(Path(path).is_file):
        return None
    data = await asyncio.to_thread(Path(path).read_bytes)
    row = await session.get(WrittenFile, path)
    name = f"{uuid.uuid4().hex}{Path(path).suffix.lower()}"
    await asyncio.to_thread(write_bytes, folder() / name, data)
    kept = KeptFile(
        path=path, name=name, action=action, title=title, target_lang=lang, movie_id=movie_id, episode_id=episode_id,
        by_us=row is not None and not await files.is_foreign(session, path),
    )
    session.add(kept)
    return kept


async def prune(session: AsyncSession, days: int) -> int:
    """Forget copies older than ``days``. The caller commits."""
    rows = list((await session.execute(select(KeptFile))).scalars())
    cutoff = utcnow() - timedelta(days=days)
    old = [r for r in rows if (r.kept_at if r.kept_at.tzinfo else r.kept_at.replace(tzinfo=timezone.utc)) < cutoff]
    for r in old:
        await session.delete(r)
        await asyncio.to_thread((folder() / r.name).unlink, True)
    return len(old)


def view(r: KeptFile) -> dict:
    return {
        "id": r.id, "title": r.title, "file": Path(r.path).name, "path": r.path, "action": r.action, "lang": r.target_lang,
        "by_us": r.by_us, "kept_at": r.kept_at.isoformat(), "movie_id": r.movie_id, "episode_id": r.episode_id,
    }


class Undo:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore):
        self.sessionmaker = sessionmaker
        self.store = store

    async def listing(self, movie_id: int | None = None, episode_id: int | None = None) -> list[dict]:
        q = select(KeptFile).order_by(KeptFile.id.desc())
        if movie_id:
            q = q.where(KeptFile.movie_id == movie_id)
        if episode_id:
            q = q.where(KeptFile.episode_id == episode_id)
        async with self.sessionmaker() as session:
            return [view(r) for r in (await session.execute(q.limit(200))).scalars()]

    async def put_back(self, kept_id: int) -> KeptFile:
        """The kept file returns to its place. What is there now is kept in turn, so this can be undone too."""
        async with self.sessionmaker() as session:
            r = await session.get(KeptFile, kept_id)
            if r is None:
                raise LookupError("That file is no longer kept.")
            copy = folder() / r.name
            if not await asyncio.to_thread(copy.is_file):
                raise CannotUndo("The kept copy is gone from the config folder, so it can't be put back.")
            q = select(TranslationRequest.id).where(
                TranslationRequest.output_path == r.path, TranslationRequest.status.in_(("pending", "in_progress")))
            if (await session.execute(q)).first():
                raise CannotUndo("This title is being translated. Wait until it has finished.")
            if not await asyncio.to_thread(Path(r.path).parent.is_dir):
                raise CannotUndo("The folder of this file is gone. The movie or episode may have been deleted or renamed.")
            data = await asyncio.to_thread(copy.read_bytes)
            try:
                before = await asyncio.to_thread(files.file_sha, r.path)
                await keep(session, self.store, r.path, "replaced", title=r.title, lang=r.target_lang,
                           movie_id=r.movie_id, episode_id=r.episode_id)
                await asyncio.to_thread(write_bytes, r.path, data)
            except OSError as e:
                raise CannotUndo("The file can't be written. Check that TransArr may write to the media folder.") from e
            sha = await asyncio.to_thread(files.file_sha, r.path) or ""
            row = await session.get(WrittenFile, r.path)
            if r.by_us:
                if row is None:
                    group = f"movie:{r.movie_id}" if r.movie_id else f"file:{r.path}"[:300]
                    row = WrittenFile(path=r.path, target_lang=r.target_lang, title=r.title, group_key=group,
                                      kind="movie" if r.movie_id else "file", movie_id=r.movie_id, episode_id=r.episode_id)
                    session.add(row)
                row.sha, row.removed_at, row.reason = sha, None, None
            elif row is not None:
                await session.delete(row)  # someone else's file again: never deleted or replaced on our own
            await session.execute(
                update(HumanArrival).where(HumanArrival.their_path == r.path, HumanArrival.their_sha == before).values(their_sha=sha))
            await session.delete(r)
            await session.commit()
        await asyncio.to_thread(copy.unlink, True)
        return r
