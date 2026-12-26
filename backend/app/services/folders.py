"""Folders TransArr looks through itself, so it also works without Radarr and Sonarr.

A person picks a folder and says what it holds. Titles are read from the names (naming.py), new files are found on a
schedule, and a file that is still being copied waits for the next look. A file Radarr or Sonarr already knows is
left to them. What can't be read is listed, and what a person types is remembered (NameFix).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import tempfile
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import config
from ..config import get_settings
from ..models import Episode, MediaFolder, Movie, NameFix, Season, Show
from . import files, naming
from . import parser as P
from .artwork import LOCAL, Artwork, sort_title
from .events import bus
from .library import HOLD_EPISODES, HOLD_MOVIES, LibraryService, changed_on_disk, drop_empty, looks_wrong, plural, same_path

log = logging.getLogger(__name__)
KINDS = ("movies", "shows", "mixed")
DEPTH = 8  # folders inside folders
SHOWN = 300  # names kept for the page
#: places of the container itself, never a library
SYSTEM = ("/proc", "/sys", "/dev", "/etc", "/run", "/usr", "/var", "/lib", "/bin", "/sbin", "/boot", "/root", "/app", "/tmp")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class FolderError(ValueError):
    """Something a person can fix, said plainly."""


# ============================================================================ the disk (no database)
@dataclass(frozen=True)
class Seen:
    path: str
    rel: str  # under the folder that was picked, with /
    size: int
    mtime: float


@dataclass
class Walk:
    files: list[Seen] = field(default_factory=list)
    error: str | None = None  # the folder itself can't be read, or is empty like an unmounted disk
    failed: list[str] = field(default_factory=list)  # folders inside it that can't


def walk(root: str, leave: set[str] = frozenset()) -> Walk:
    """Every video under this folder. `leave`: folders inside it that were added on their own."""
    out = Walk()
    been: set[str] = set()

    def into(d: str, rel: str, depth: int) -> None:
        real = os.path.realpath(d)
        if real in been:
            return  # a link that leads back
        been.add(real)
        try:
            with os.scandir(d) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as e:
            if rel:
                out.failed.append(d)
            else:
                out.error = "It isn't there." if isinstance(e, FileNotFoundError) else "It can't be read."
            return
        if not rel and not entries:
            out.error = "It's empty."
        for e in entries:
            try:
                if e.is_dir():
                    if depth < DEPTH and not naming.skip_dir(e.name, bool(rel)) and same_path(e.path) not in leave:
                        into(e.path, f"{rel}{e.name}/", depth + 1)
                    continue
                stem, ext = os.path.splitext(e.name)
                if ext.lower() in P.VIDEO_EXTS and not naming.skip_file(stem):
                    st = e.stat()
                    out.files.append(Seen(e.path, rel + e.name, st.st_size, st.st_mtime))
            except OSError:
                out.failed.append(e.path)

    into(root, "", 0)
    return out


def still_growing(seen: list[Seen], quiet_for: float) -> set[str]:
    """New files that changed since they were listed, or were written to a moment ago: a download or copy still running."""
    now = time.time()
    out = set()
    for f in seen:
        try:
            st = os.stat(f.path)
        except OSError:
            out.add(f.path)
            continue
        if st.st_size == 0 or st.st_size != f.size or st.st_mtime != f.mtime or 0 <= now - st.st_mtime < quiet_for:
            out.add(f.path)
    return out


def mounts() -> list[str]:
    """Folders of the host this container was given, besides /config."""
    if not sys.platform.startswith("linux"):
        return []
    try:
        lines = Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    own = str(get_settings().config_dir)
    found = []
    for line in lines:
        parts = line.split(" ")
        if len(parts) < 5:
            continue
        at = parts[4].replace("\\040", " ").replace("\\011", "\t").replace("\\134", "\\")
        inside = any(at == s or at.startswith(s + "/") for s in (*SYSTEM, own))
        if at != "/" and not inside and os.path.isdir(at):
            found.append(at)
    return sorted(set(found))


def places() -> list[str]:
    """Where a folder can be picked: the media folder and whatever else was mounted, without one inside another."""
    media = str(get_settings().media_dir)
    out: list[str] = []
    for p in sorted({*([media] if os.path.isdir(media) else []), *mounts()}, key=len):
        if not any(_inside(p, q) for q in out):
            out.append(p)
    return out


def _inside(path: str, root: str) -> bool:
    a, b = same_path(path), same_path(root)
    return a == b or a.startswith(b.rstrip(os.sep) + os.sep)


def checked(path: str) -> str:
    """The folder a person asked for, if it is one they may pick."""
    real = os.path.realpath(path.strip())
    if not any(_inside(real, os.path.realpath(p)) for p in places()):
        raise FolderError("TransArr can't see this folder. Pick one inside a folder that its container was given.")
    if not os.path.isdir(real):
        raise FolderError("This folder isn't there.")
    return os.path.normpath(path.strip())


def can_write(path: str) -> bool:
    """Subtitles are saved next to the videos, so better to know before anything is paid for."""
    try:
        with tempfile.NamedTemporaryFile(prefix=".transarr-", dir=path):
            return True
    except OSError:
        return False


def browse(path: str | None) -> dict:
    """The folders in one folder, or the places to start from."""
    top = places()
    if not path and len(top) != 1:
        return {"path": None, "parent": None, "folders": [{"name": p, "path": p} for p in top]}
    here = checked(path or top[0])
    try:
        with os.scandir(here) as it:
            inside = sorted((e.name for e in it if e.is_dir() and not naming.skip_dir(e.name, False)), key=str.lower)
    except OSError:
        raise FolderError("This folder can't be read.") from None
    at_top = any(same_path(here) == same_path(p) for p in top)
    return {"path": here, "parent": None if at_top else os.path.dirname(here), "top": at_top and len(top) == 1,
            "folders": [{"name": n, "path": os.path.join(here, n)} for n in inside]}


# ============================================================================ names
def read_name(f: Seen, kind: str, root: str, fixes: dict[str, NameFix]) -> naming.Named | None:
    """What this file is: what a person said about it, else its name. None when they said to leave it out."""
    own = fixes.get(f"file|{f.path}")
    if own and own.ignored:
        return None
    whole = fixes.get(f"dir|{os.path.dirname(f.path)}")
    try:
        n = naming.read(f.rel, kind, os.path.basename(root))
    except naming.Unreadable:
        said = own if own and own.title else whole
        if said is None:
            raise
        if said.kind == "movie":
            return naming.Named("movie", said.title, said.year, ids=_ids(said))
        at = (said.season, said.episode, None) if said.season is not None and said.episode is not None else naming.numbers(f.rel, os.path.basename(root))
        if at is None:
            raise naming.Unreadable("episode", "The name doesn't say which season and episode it is.") from None
        return naming.Named("episode", said.title, said.year, *at, ids=_ids(said))
    said = own or (fixes.get(f"name|{n.key}") if n.kind == "episode" else None)
    if said and said.title:
        n = replace(n, title=said.title, year=said.year, ids=_ids(said) or n.ids)
        if own and own.kind == "episode" and own.season is not None and own.episode is not None:
            n = replace(n, kind="episode", season=own.season, episode=own.episode, last_episode=None)
    return n


def _ids(f: NameFix) -> tuple[tuple[str, str], ...]:
    return (("tmdb", str(f.tmdb_id)),) if f.tmdb_id else ()


def tell_apart(seen: list[Seen], kind: str, root: str, fixes: dict[str, NameFix]) -> tuple[list[tuple[Seen, naming.Named]], list[dict], int]:
    """(what each file is, the ones nobody can tell, how many a person left out)"""
    named: list[tuple[Seen, naming.Named]] = []
    unknown: list[dict] = []
    left_out = 0
    for f in seen:
        try:
            n = read_name(f, kind, root, fixes)
        except naming.Unreadable as e:
            unknown.append({"path": f.path, "name": f.rel, "needs": e.needs, "why": str(e)})
            continue
        if n is None:
            left_out += 1
        else:
            named.append((f, n))
    return list(zip([f for f, _ in named], naming.one_year([n for _, n in named]))), unknown, left_out


def ep_title(n: naming.Named) -> str | None:
    if n.last_episode:
        return n.episode_title or f"Episodes {n.episode} to {n.last_episode}"
    return n.episode_title


# ============================================================================ service
@dataclass
class Look:
    """What one look through the folders found."""

    files: int = 0
    movies: int = 0
    episodes: int = 0
    removed: int = 0
    unknown: int = 0
    waiting: int = 0
    held: int = 0
    held_titles: list[str] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)  # (folder, what is wrong)

    def message(self) -> str:
        parts = []
        if self.movies:
            parts.append(plural(self.movies, "new movie"))
        if self.episodes:
            parts.append(plural(self.episodes, "new episode"))
        if self.removed:
            parts.append(f"{self.removed} deleted")
        if self.held:
            parts.append(f"{plural(self.held, 'title')} vanished and wait for your OK")
        if self.waiting:
            parts.append(f"{plural(self.waiting, 'file')} still being copied")
        if parts and self.unknown:
            parts.append(f"{plural(self.unknown, 'file')} without a clear name")
        return ", ".join(parts) or f"nothing new, {plural(self.files, 'video')}"


class FolderService:
    def __init__(self, library: LibraryService, artwork: Artwork):
        self.library, self.artwork = library, artwork
        self.sessionmaker, self.store = library.sessionmaker, library.store
        self.active = False  # there is a folder to look through
        self.settle = 4.0  # seconds between two looks at a new file, to see it grow
        self.quiet_for = 60.0  # seconds a new file must have been left alone
        self._lock = asyncio.Lock()
        self._again = False
        self.on_change = lambda: None  # folders were added or removed: the schedule may start or stop
        self.start = lambda: False  # runs the task that looks; False when it is running already

    async def load(self) -> None:
        async with self.sessionmaker() as session:
            paths = list((await session.execute(select(MediaFolder.path))).scalars())
        self.active = bool(paths)
        config.added_folders.clear()
        config.added_folders.update(Path(p) for p in paths)
        self.on_change()
        bus.publish("folders.changed", {})

    # ------------------------------------------------------------------ what people do
    async def listing(self) -> list[dict]:
        async with self.sessionmaker() as session:
            rows = list((await session.execute(select(MediaFolder).order_by(MediaFolder.path))).scalars())
        return [{"id": r.id, "path": r.path, "kind": r.kind, "looked_at": r.looked_at.isoformat() if r.looked_at else None,
                 "movies": 0, "episodes": 0, "shows": 0, "unknown": [], "unknown_count": 0, "waiting": 0, "left_out": 0, "elsewhere": 0, "error": None,
                 **json.loads(r.state_json or "{}")} for r in rows]

    async def preview(self, path: str, kind: str) -> dict:
        """What adding this folder would find. Changes nothing."""
        path = checked(path)
        async with self.sessionmaker() as session:
            fixes = {f.key: f for f in (await session.execute(select(NameFix))).scalars()}
            theirs = await self._theirs(session)
            others = {same_path(p) for p in (await session.execute(select(MediaFolder.path))).scalars()} - {same_path(path)}
        w = await asyncio.to_thread(walk, path, others)
        if w.error and w.error != "It's empty.":
            raise FolderError("This folder can't be read.")
        mine = [f for f in w.files if same_path(f.path) not in theirs]
        named, unknown, _ = await asyncio.to_thread(tell_apart, mine, kind, path, fixes)
        movies = sorted(({"title": n.title, "year": n.year, "name": f.rel} for f, n in named if n.kind == "movie"), key=lambda m: m["title"].lower())
        shows: dict[str, dict] = {}
        for _, n in named:
            if n.kind == "episode":
                s = shows.setdefault(n.key, {"title": n.title, "year": n.year, "seasons": set(), "episodes": 0})
                s["seasons"].add(n.season)
                s["episodes"] += 1
        return {
            "path": path, "kind": kind, "files": len(w.files), "elsewhere": len(w.files) - len(mine),
            "movies": movies[:SHOWN], "movie_count": len(movies),
            "shows": sorted(({**s, "seasons": len(s["seasons"])} for s in shows.values()), key=lambda s: s["title"].lower())[:SHOWN],
            "show_count": len(shows), "episode_count": sum(s["episodes"] for s in shows.values()),
            "unknown": unknown[:SHOWN], "unknown_count": len(unknown), "can_write": await asyncio.to_thread(can_write, path),
        }

    async def add(self, path: str, kind: str) -> int:
        path = checked(path)
        async with self.sessionmaker() as session:
            for p in (await session.execute(select(MediaFolder.path))).scalars():
                if same_path(p) == same_path(path):
                    raise FolderError("This folder is already in the list.")
            row = MediaFolder(path=path, kind=kind)
            session.add(row)
            await session.commit()
        await self.load()
        return row.id

    async def change(self, folder_id: int, kind: str) -> None:
        async with self.sessionmaker() as session:
            row = await session.get(MediaFolder, folder_id)
            if row is None:
                raise FolderError("This folder is no longer in the list.")
            row.kind = kind
            await session.commit()

    async def remove(self, folder_id: int) -> int:
        """Its titles leave the library. Nothing is deleted from the disk."""
        async with self._lock, self.library._locks["movies"], self.library._locks["shows"], self.sessionmaker() as session:
            row = await session.get(MediaFolder, folder_id)
            if row is None:
                return 0
            movies = list((await session.execute(select(Movie).where(Movie.folder_id == folder_id, Movie.radarr_id < 0))).scalars())
            eps = list((await session.execute(select(Episode).where(Episode.folder_id == folder_id, Episode.sonarr_id < 0))).scalars())
            await self._drop(session, movies, eps)
            await drop_empty(session)
            await session.delete(row)
            await session.commit()
        await self.load()
        await self.store.update({"folders_held": []})
        self._changed()
        return len(movies) + len(eps)

    async def say_file(self, path: str, whole_folder: bool, kind: str, title: str, year: int | None, season: int | None, episode: int | None,
                       tmdb_id: int | None = None) -> None:
        """A person says what a file is that couldn't be read. With `whole_folder`, also the others in its folder."""
        key = f"dir|{os.path.dirname(path)}" if whole_folder else f"file|{path}"
        await self._say(NameFix(key=key, kind=kind, title=title, year=year, tmdb_id=tmdb_id,
                                season=None if whole_folder else season, episode=None if whole_folder else episode))
        await self._forget_unknown(path, whole_folder)

    async def leave_out(self, paths: list[str]) -> None:
        for p in paths:
            await self._say(NameFix(key=f"file|{p}", ignored=True))
            await self._forget_unknown(p, False)

    async def take_back(self) -> None:
        """The files that were left out are listed again at the next look."""
        async with self.sessionmaker() as session:
            await session.execute(delete(NameFix).where(NameFix.ignored.is_(True)))
            await session.commit()

    async def _say(self, fix: NameFix) -> None:
        async with self.sessionmaker() as session:
            await session.merge(fix)
            await session.commit()

    async def _forget_unknown(self, path: str, whole_folder: bool) -> None:
        async with self.sessionmaker() as session:
            for row in (await session.execute(select(MediaFolder))).scalars():
                state = json.loads(row.state_json or "{}")
                keep = [u for u in state.get("unknown", []) if not (u["path"] == path or whole_folder and os.path.dirname(u["path"]) == os.path.dirname(path))]
                gone = len(state.get("unknown", [])) - len(keep)
                if gone:
                    row.state_json = json.dumps({**state, "unknown": keep, "unknown_count": state["unknown_count"] - gone}, ensure_ascii=False)
            await session.commit()
        bus.publish("folders.changed", {})

    async def rename(self, title: str, year: int | None, tmdb_id: int | None, movie_id: int | None = None, show_id: int | None = None) -> bool:
        """A person corrects a title from a folder. True when another look is needed, as it joins another show."""
        async with self._lock, self.sessionmaker() as session:
            o: Movie | Show | None = await session.get(Movie, movie_id) if movie_id else await session.get(Show, show_id)
            if o is None or not o.from_folder:
                raise FolderError("Only a title from a folder can be renamed here. Radarr and Sonarr decide the others.")
            fixes = {f.key: f for f in (await session.execute(select(NameFix))).scalars()}
            key = naming.key_of(title, year)
            joins = False
            if isinstance(o, Movie):
                await session.merge(NameFix(key=f"file|{o.file_path}", kind="movie", title=title, year=year, tmdb_id=tmdb_id))
            else:
                other = select(Show.id).where(Show.sonarr_id < 0, Show.folder_key == key, Show.id != o.id)
                joins = (await session.execute(other)).first() is not None
                roots = {f.id: f for f in (await session.execute(select(MediaFolder))).scalars()}
                for e in (await session.execute(select(Episode).where(Episode.show_id == o.id))).scalars():
                    root = roots.get(e.folder_id)
                    if root is None or not e.file_path:
                        continue
                    for k in self._keys_of(e.file_path, root, fixes):
                        old = fixes.get(k)
                        await session.merge(NameFix(key=k, kind="episode", title=title, year=year, tmdb_id=tmdb_id,
                                                    season=old.season if old else None, episode=old.episode if old else None))
            if not joins:
                o.title, o.sort_title, o.year, o.folder_key = title, sort_title(title), year, key
                o.title_fixed, o.poster_url, o.backdrop_url, o.looked_up_at, o.tmdb_id = True, None, None, None, tmdb_id
                if isinstance(o, Movie):
                    o.imdb_id = None
                else:
                    o.tvdb_id = None
            await session.commit()
        if not joins:
            await self.artwork.fill()
            self._changed()
        return joins

    @staticmethod
    def _keys_of(path: str, root: MediaFolder, fixes: dict[str, NameFix]) -> list[str]:
        """Under which names this episode's show was read."""
        try:
            n = naming.read(os.path.relpath(path, root.path).replace(os.sep, "/"), root.kind, os.path.basename(root.path))
        except naming.Unreadable:
            return [k for k in (f"file|{path}", f"dir|{os.path.dirname(path)}") if k in fixes and not fixes[k].ignored]
        own = f"file|{path}"
        return [own] if own in fixes else [f"name|{n.key}"]

    # ------------------------------------------------------------------ looking
    async def look(self, confirm_removed: bool = False) -> Look:
        """Go through every folder. One look at a time; asked again meanwhile, it goes round once more."""
        if self._lock.locked():
            self._again = True
        async with self._lock:
            self._again = False
            out, fresh = await self._look(confirm_removed)
            while self._again:  # a name was typed while it was busy
                self._again = False
                first = out
                out, more = await self._look(confirm_removed)
                out.movies, out.episodes, out.removed = first.movies + out.movies, first.episodes + out.episodes, first.removed + out.removed
                fresh |= more
        self._changed()  # the titles are there; their posters follow
        if await self.artwork.fill(fresh):
            self._changed()
        return await self.look(confirm_removed) if self._again and not self._lock.locked() else out

    def look_soon(self) -> None:
        if self.active and not self.start():
            self._again = True

    async def look_up_again(self) -> None:
        """Another key or server: titles without a poster are looked for again now, not next week."""
        async with self.sessionmaker() as session:
            for model, number in ((Movie, Movie.radarr_id), (Show, Show.sonarr_id)):
                await session.execute(update(model).where(number < 0, model.poster_url.is_(None) | model.poster_url.startswith(LOCAL)).values(looked_up_at=None))
            await session.commit()

    def _changed(self) -> None:
        for kind in ("movies", "shows"):  # a folder can hold both
            bus.publish("library.changed", {"kind": kind})
        bus.publish("folders.changed", {})

    async def _theirs(self, session: AsyncSession) -> set[str]:
        """Files that Radarr and Sonarr look after. Once disconnected, their titles can be taken over by a folder."""
        out: set[str] = set()
        for on, col, num in ((self.store.radarr_configured(), Movie.file_path, Movie.radarr_id), (self.store.sonarr_configured(), Episode.file_path, Episode.sonarr_id)):
            if on:
                out |= {same_path(p) for p in (await session.execute(select(col).where(num > 0, col.is_not(None)))).scalars()}
        return out

    async def _drop(self, session: AsyncSession, movies: list[Movie], eps: list[Episode]) -> None:
        for m in movies:
            await files.forget_owner(session, movie=m)
            await session.delete(m)
        for e in eps:
            await files.forget_owner(session, episodes=[e])
            await session.delete(e)

    async def _look(self, confirm_removed: bool) -> tuple[Look, set[int]]:
        out = Look()
        fresh_shows: set[int] = set()
        async with self.library._locks["movies"], self.library._locks["shows"], self.sessionmaker() as session:
            rows = list((await session.execute(select(MediaFolder))).scalars())
            fixes = {f.key: f for f in (await session.execute(select(NameFix))).scalars()}
            theirs = await self._theirs(session)
            roots = {same_path(r.path) for r in rows}
            walks = dict(zip([r.id for r in rows], await asyncio.gather(*(asyncio.to_thread(walk, r.path, roots - {same_path(r.path)}) for r in rows))))

            # ---- what is what
            named: list[tuple[MediaFolder, Seen, naming.Named]] = []
            present: set[str] = set()
            state: dict[int, dict] = {}
            for r in rows:
                w = walks[r.id]
                mine = [f for f in w.files if same_path(f.path) not in theirs]
                present |= {same_path(f.path) for f in mine}
                got, unknown, left_out = await asyncio.to_thread(tell_apart, mine, r.kind, r.path, fixes)
                named += [(r, f, n) for f, n in got]
                out.files += len(mine)
                out.unknown += len(unknown)
                state[r.id] = {"unknown": unknown[:SHOWN], "unknown_count": len(unknown), "left_out": left_out,
                               "elsewhere": len(w.files) - len(mine), "error": w.error}
                if w.error and (w.error != "It's empty." or r.looked_at):
                    out.errors.append((r.path, w.error))

            # ---- what we know
            in_named = {same_path(f.path) for _, f, _ in named}
            def ours(o: Movie | Episode, number: int, connected: bool) -> bool:
                return number < 0 or (not connected and bool(o.file_path) and same_path(o.file_path) in in_named)

            all_movies = (await session.execute(select(Movie).where(Movie.file_path.is_not(None)))).scalars()
            all_eps = (await session.execute(select(Episode).where(Episode.file_path.is_not(None)))).scalars()
            movies = {same_path(m.file_path): m for m in all_movies if ours(m, m.radarr_id, self.store.radarr_configured())}
            eps = {same_path(e.file_path): e for e in all_eps if ours(e, e.sonarr_id, self.store.sonarr_configured())}
            shows = {s.id: s for s in (await session.execute(select(Show))).scalars()}

            # a file that now counts as the other kind (a person changed the folder, or named it) starts anew
            other_kind: list[Movie | Episode] = []
            for _, f, n in named:
                wrong = eps if n.kind == "movie" else movies
                if o := wrong.pop(same_path(f.path), None):
                    other_kind.append(o)

            # ---- new files, except the ones still being written
            new = [(r, f, n) for r, f, n in named if same_path(f.path) not in movies and same_path(f.path) not in eps]
            if new:
                await asyncio.sleep(self.settle)
                growing = await asyncio.to_thread(still_growing, [f for _, f, _ in new], self.quiet_for)
            else:
                growing = set()
            out.waiting = len(growing)
            for r in rows:
                state[r.id]["waiting"] = sum(1 for x, f, _ in new if x.id == r.id and f.path in growing)

            # ---- gone, moved or replaced
            def readable(o: Movie | Episode) -> bool:
                w = walks.get(o.folder_id)
                return w is not None and not w.error and not any(_inside(o.file_path, d) for d in w.failed)

            by_id = {r.id for r in rows}
            gone: list[Movie | Episode] = [
                o for known in (movies, eps) for p, o in known.items()
                if p not in present and p not in theirs and (readable(o) or o.folder_id not in by_id)
            ]
            by_mark = {(o.file_size, int(o.file_mtime or 0)): o for o in gone if o.file_size}

            def meaning(o: Movie | Episode) -> tuple:
                if isinstance(o, Movie):
                    return ("movie", o.folder_key)
                s = shows.get(o.show_id)
                return ("episode", s.folder_key if s else None, o.season_number, o.episode_number)

            by_meaning = {meaning(o): o for o in gone}

            def meant(n: naming.Named) -> tuple:
                return ("movie", n.key) if n.kind == "movie" else ("episode", n.key, n.season, n.episode)

            taken: dict[str, Movie | Episode] = {}
            for _, f, n in new:
                old = by_mark.get((f.size, int(f.mtime))) or by_meaning.get(meant(n))
                if old is None or old not in gone or isinstance(old, Movie) != (n.kind == "movie"):
                    continue
                gone.remove(old)  # the same title under another name, or a better copy of it: it keeps its history
                if f.path not in growing:
                    taken[same_path(f.path)] = old

            gone_movies = [o for o in gone if isinstance(o, Movie)]
            gone_eps = [o for o in gone if isinstance(o, Episode)]
            if not confirm_removed and (looks_wrong(len(movies), len(gone_movies), HOLD_MOVIES) or looks_wrong(len(eps), len(gone_eps), HOLD_EPISODES)):
                names = {o.title if isinstance(o, Movie) else shows[o.show_id].title for o in gone}
                out.held, out.held_titles = len(gone), sorted(names)[:12]
            else:
                await self._drop(session, gone_movies, gone_eps)
                out.removed = len(gone)
            await self._drop(session, [o for o in other_kind if isinstance(o, Movie)], [o for o in other_kind if isinstance(o, Episode)])

            # ---- write it down
            touched: list[Movie | Episode] = []
            next_movie = min([0, *(await session.execute(select(Movie.radarr_id))).scalars()]) - 1
            next_show = min([0, *(s.sonarr_id for s in shows.values())]) - 1
            next_ep = min([0, *(await session.execute(select(Episode.sonarr_id))).scalars()]) - 1
            by_key = {s.folder_key: s for s in shows.values() if s.folder_key}
            keys_now = {n.key for _, _, n in named if n.kind == "episode"}
            seasons: dict[tuple[int, int], Season] = {
                (s.show_id, s.number): s for s in (await session.execute(select(Season))).scalars()
            }
            for r, f, n in named:
                if f.path in growing:
                    continue
                p = same_path(f.path)
                since = datetime.fromtimestamp(min(max(f.mtime, 0), time.time()), timezone.utc) if r.looked_at is None else utcnow()
                ids = dict(n.ids)
                known: Movie | Episode | None = (movies if n.kind == "movie" else eps).get(p) or taken.get(p)
                if n.kind == "movie":
                    m = known
                    if m is None:
                        m = Movie(radarr_id=next_movie, include=bool(self.store["radarr_default_include"]), added_at=since, subtitles=[], title=n.title)
                        next_movie -= 1
                        session.add(m)
                        out.movies += 1
                        touched.append(m)
                    elif m.file_path != f.path:
                        m.scan_sig, m.added_at = None, since
                        touched.append(m)
                    if m.radarr_id > 0:  # was Radarr's, which is no longer connected
                        m.radarr_id, m.folder_key = next_movie, n.key
                        next_movie -= 1
                    self._entitle(m, n, f"file|{f.path}" in fixes)
                    m.imdb_id = m.imdb_id or ids.get("imdb")
                    m.file_path, m.remote_path, m.folder_id, m.synced_at = f.path, None, r.id, utcnow()
                    continue
                e = known
                show = by_key.get(n.key)
                if show is None and e is not None and (mine_ := shows.get(e.show_id)) and mine_.folder_key not in keys_now:
                    show = mine_  # the whole show was renamed
                if show is None:
                    show = Show(sonarr_id=next_show, include=bool(self.store["sonarr_default_include"]), added_at=since, title=n.title)
                    next_show -= 1
                    session.add(show)
                elif show.sonarr_id > 0:
                    show.sonarr_id, show.folder_key = next_show, n.key
                    next_show -= 1
                said = f"file|{f.path}" in fixes or f"dir|{os.path.dirname(f.path)}" in fixes or any(
                    x.title == n.title and x.year == n.year for k, x in fixes.items() if k.startswith("name|"))
                self._entitle(show, n, said)
                show.tvdb_id = show.tvdb_id or (int(ids["tvdb"]) if ids.get("tvdb", "").isdigit() else None)
                own = naming.show_folder(f.rel)
                show.remote_path, show.synced_at = os.path.join(r.path, own) if own else None, utcnow()
                by_key[n.key] = show
                await session.flush()
                shows[show.id] = show
                season = seasons.get((show.id, n.season))
                if season is None:
                    season = seasons[(show.id, n.season)] = Season(show_id=show.id, number=n.season, include=True)
                    session.add(season)
                    await session.flush()
                if e is None:
                    e = Episode(sonarr_id=next_ep, include=True, added_at=since, subtitles=[])
                    next_ep -= 1
                    out.episodes += 1
                    fresh_shows.add(show.id)
                    touched.append(e)
                    session.add(e)
                elif e.file_path != f.path:
                    e.scan_sig, e.added_at = None, since
                    touched.append(e)
                if e.sonarr_id > 0:
                    e.sonarr_id = next_ep
                    next_ep -= 1
                if (e.season_number, e.episode_number) != (n.season, n.episode):
                    e.title = e.air_date = None
                e.show_id, e.season_id, e.season_number, e.episode_number = show.id, season.id, n.season, n.episode
                e.title, e.air_date = e.title or ep_title(n), e.air_date or n.air_date
                e.file_path, e.remote_path, e.folder_id, e.synced_at = f.path, None, r.id, utcnow()
                if show.added_at is None or (r.looked_at is None and e.added_at and _aware(e.added_at) > _aware(show.added_at)):
                    show.added_at = e.added_at
            await drop_empty(session)

            for r in rows:
                mine_eps = [n for x, f, n in named if x.id == r.id and n.kind == "episode" and f.path not in growing]
                state[r.id].update(
                    movies=sum(1 for x, f, n in named if x.id == r.id and n.kind == "movie" and f.path not in growing),
                    episodes=len(mine_eps), shows=len({n.key for n in mine_eps}),
                )
                if walks[r.id].error and r.looked_at:  # its titles stay, so the last numbers do too
                    state[r.id] = {**json.loads(r.state_json or "{}"), "error": walks[r.id].error}
                r.state_json = json.dumps(state[r.id], ensure_ascii=False)
                if not walks[r.id].error:
                    r.looked_at = utcnow()
            await session.commit()  # reading the files can take minutes: never hold the database meanwhile

            # ---- subtitles: of new files, and where something next to the video changed
            here = {id(o) for o in touched}
            rest = [o for known in (movies, eps) for p, o in known.items() if p in present and id(o) not in here and o not in other_kind]
            known_files = {i: (o.file_path, {s.path: s.size for s in o.subtitles if s.kind == "sidecar"}, o.file_missing, o.file_size) for i, o in enumerate(rest)}
            touched += [rest[i] for i in await asyncio.to_thread(changed_on_disk, known_files)]
            upgraded = await self.library.scan_into(session, touched, "folders") if touched else []
            await session.commit()
        self.library._upgraded("movie", [o.id for o in upgraded if isinstance(o, Movie)])
        self.library._upgraded("episode", [o.id for o in upgraded if isinstance(o, Episode)])
        if touched:
            await self.library._after_sync()
        return out, fresh_shows

    @staticmethod
    def _entitle(o: Movie | Show, n: naming.Named, said: bool) -> None:
        """The title from the name, unless this title already has a better one for the same name."""
        if o.folder_key == n.key:
            o.title_fixed = bool(o.title_fixed or said)
            return
        o.title_fixed = said
        o.title, o.sort_title, o.year, o.folder_key = n.title, sort_title(n.title), n.year, n.key
        o.poster_url = o.backdrop_url = o.looked_up_at = None
        tmdb = dict(n.ids).get("tmdb", "")
        o.tmdb_id = int(tmdb) if tmdb.isdigit() else None


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
