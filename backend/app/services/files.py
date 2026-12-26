"""The subtitles TransArr wrote itself, and what to do with them when their movie or episode is deleted.

Every file we write is remembered with a fingerprint of its content. A file is only ever deleted when it
is in this list, still has the content we gave it, its movie or episode has left the library, and no video is left beside it.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..config import get_settings
from ..models import Episode, MediaFolder, Movie, PathMapping, Show, TranslationRequest, WrittenFile
from . import parser as P
from .events import bus
from .journal import Journal

log = logging.getLogger(__name__)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def file_sha(path: str | Path) -> str | None:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _has_video(sub: Path) -> bool:
    """Its video is still there: the title only left the library, the subtitle is not a leftover."""
    try:
        return any(
            f.suffix.lower() in P.VIDEO_EXTS and sub.name.lower().startswith(f.stem.lower() + ".") for f in sub.parent.iterdir()
        )
    except OSError:
        return True  # when in doubt, keep it


def _state(path: str, sha: str) -> str:
    """ours | in_use | changed | gone | unreachable"""
    p = Path(path)
    if p.exists():
        if _has_video(p):
            return "in_use"
        return "ours" if file_sha(p) == sha else "changed"
    # A missing file only counts as gone when the library itself is there: an unplugged NAS must not
    # look like an empty one. Its folder (or the one above, when the whole movie folder went) proves it.
    for folder in list(p.parents)[1:4]:
        try:
            if folder.is_dir():
                return "gone" if any(folder.iterdir()) else "unreachable"
        except OSError:
            return "unreachable"
    return "unreachable"


# ============================================================================ remembering
async def remember(session: AsyncSession, req: TranslationRequest, path: str | None = None) -> None:
    """Note a file we just wrote (the subtitle, or ``path`` for an extra file of the same title). The caller commits."""
    path = path or req.output_path
    row = await session.get(WrittenFile, path) or WrittenFile(path=path)
    row.sha = await asyncio.to_thread(file_sha, path) or ""
    row.target_lang, row.written_at, row.removed_at, row.reason = req.target_lang, utcnow(), None, None
    row.movie_id, row.episode_id = req.movie_id, req.episode_id
    row.group_key, row.title, row.kind = f"file:{path}"[:300], req.title, "file"
    if req.movie_id:
        row.group_key, row.kind = f"movie:{req.movie_id}", "movie"
    elif req.episode_id:
        ep = await session.get(Episode, req.episode_id)
        show = await session.get(Show, ep.show_id) if ep else None
        if ep and show:
            season = f"season {ep.season_number}" if ep.season_number else "specials"
            row.group_key, row.title, row.kind = f"show:{show.id}:{ep.season_number}", f"{show.title}, {season}", "show"
    session.add(row)


async def is_foreign(session: AsyncSession, path: str) -> bool:
    """Someone else's file, or ours after a person changed it, is at this path."""
    row = await session.get(WrittenFile, path)

    def check() -> bool:
        return Path(path).exists() and (row is None or file_sha(path) != row.sha)

    return await asyncio.to_thread(check)


async def our_paths(session: AsyncSession) -> set[str]:
    return set((await session.execute(select(WrittenFile.path))).scalars())


async def forget_owner(session: AsyncSession, *, movie: Movie | None = None, episodes: list[Episode] | None = None) -> None:
    """The title leaves the library: its files become leftovers. The caller commits."""
    q = update(WrittenFile).where(WrittenFile.removed_at.is_(None))
    if movie is not None:
        await session.execute(q.where(WrittenFile.movie_id == movie.id).values(removed_at=utcnow(), reason="deleted"))
    if episodes:
        ids = [e.id for e in episodes]
        await session.execute(q.where(WrittenFile.episode_id.in_(ids)).values(removed_at=utcnow(), reason="deleted"))


async def check_owner(session: AsyncSession, owner: Movie | Episode) -> None:
    """After a rescan: files next to the current video belong to it, files of a replaced video are leftovers."""
    column = WrittenFile.movie_id if isinstance(owner, Movie) else WrittenFile.episode_id
    present = {s.path for s in owner.subtitles if s.kind == "sidecar"}
    if present:
        back = select(WrittenFile).where(WrittenFile.path.in_(present), WrittenFile.removed_at.is_not(None))
        for row in (await session.execute(back)).scalars():
            row.removed_at = row.reason = None
            row.movie_id = owner.id if isinstance(owner, Movie) else None
            row.episode_id = None if isinstance(owner, Movie) else owner.id
    if owner.file_missing or not owner.file_path:
        return
    video = Path(owner.file_path)
    for row in (await session.execute(select(WrittenFile).where(column == owner.id, WrittenFile.removed_at.is_(None)))).scalars():
        name = Path(row.path).name
        if row.path not in present and not name.startswith(video.stem + ".") and await asyncio.to_thread(Path(row.path).exists):
            row.removed_at, row.reason = utcnow(), "replaced"


# ============================================================================ leftovers
class Leftovers:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]):
        self.sessionmaker = sessionmaker
        self.journal = Journal(sessionmaker)

    async def _roots(self, session: AsyncSession) -> list[Path]:
        mapped = (await session.execute(select(PathMapping.local_prefix))).scalars()
        added = (await session.execute(select(MediaFolder.path))).scalars()
        return [get_settings().media_dir.resolve(), *(Path(m).resolve() for m in [*mapped, *added])]

    async def listing(self) -> list[dict]:
        """Leftover files grouped by movie or season. Rows whose file is already gone are dropped."""
        async with self.sessionmaker() as session:
            rows = list(
                (
                    await session.execute(
                        select(WrittenFile).where(WrittenFile.removed_at.is_not(None)).order_by(WrittenFile.removed_at.desc())
                    )
                ).scalars()
            )
            states = await asyncio.to_thread(lambda: [_state(r.path, r.sha) for r in rows])
            groups: dict[str, dict] = {}
            for r, state in zip(rows, states):
                if state in ("gone", "changed"):  # nothing left to do, or no longer ours alone
                    await session.delete(r)
                    continue
                if state in ("unreachable", "in_use"):
                    continue
                g = groups.setdefault(r.group_key, {
                    "key": r.group_key, "title": r.title, "kind": r.kind, "reason": r.reason or "deleted",
                    "removed_at": r.removed_at.isoformat() if r.removed_at else None, "files": [],
                })
                g["files"].append(r.path)
            await session.commit()
        return list(groups.values())

    async def remove(self, keys: list[str] | None = None) -> dict:
        """Delete leftover files. Only files we wrote, unchanged, inside the library folders."""
        deleted, kept, failed = 0, 0, []
        async with self.sessionmaker() as session:
            q = select(WrittenFile).where(WrittenFile.removed_at.is_not(None))
            if keys is not None:
                q = q.where(WrittenFile.group_key.in_(keys))
            rows = list((await session.execute(q)).scalars())
            roots = await self._roots(session)
            for r in rows:
                p = Path(r.path)
                state = await asyncio.to_thread(_state, r.path, r.sha)
                inside = any(root in p.resolve().parents for root in roots)
                if state == "in_use":
                    kept += 1
                    continue
                if state == "unreachable":
                    failed.append(r.path)
                    continue
                if state == "ours" and inside and p.suffix.lower() in P.SUB_EXTS:
                    try:
                        await asyncio.to_thread(p.unlink)
                        deleted += 1
                    except OSError as e:
                        log.warning("could not delete %s: %s", p, e)
                        failed.append(r.path)
                        continue
                elif state != "gone":
                    kept += 1
                await session.execute(delete(WrittenFile).where(WrittenFile.path == r.path))
            await session.commit()
        if deleted:
            await self.journal.note(f"Deleted {deleted} leftover subtitle{'' if deleted == 1 else 's'}",
                                    "Their movies or episodes are no longer in your library.", "cleanup")
        bus.publish("leftovers.changed", {})
        return {"deleted": deleted, "kept": kept, "failed": len(failed)}
