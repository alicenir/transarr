"""Library sync from Radarr/Sonarr, subtitle indexing, and path-mapping auto-detection."""
from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .. import languages
from ..config import get_settings
from ..connectors import probe as probe_mod
from ..connectors.base import ArrError, PathMappings
from ..connectors import mediaserver
from ..connectors.bazarr import BazarrClient
from ..connectors.radarr import RadarrClient
from ..connectors.sonarr import SonarrClient
from ..models import Episode, Movie, PathMapping, Season, Show, Subtitle
from ..settings_store import SettingsStore
from . import files
from . import parser as P
from .events import bus
from .journal import Journal

log = logging.getLogger(__name__)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ============================================================================ scanning (I/O, no DB)
@dataclass
class FoundSub:
    kind: str
    path: str
    lang: str | None
    caption: str
    fmt: str | None
    title: str | None = None
    created_by_us: bool = False
    valid: bool = True
    size: int | None = None


@dataclass
class ScanResult:
    exists: bool
    size: int | None = None
    mtime: float | None = None
    sidecars: list[FoundSub] = field(default_factory=list)
    embedded: list[FoundSub] | None = None  # None = not probed this time (keep previous rows)
    probe_error: str | None = None

    @property
    def sig(self) -> str | None:
        return f"{self.size}:{int(self.mtime or 0)}" if self.exists else None


def _size(p: Path) -> int | None:
    try:
        return p.stat().st_size
    except OSError:
        return None


def scan_sidecars(video_path: str, our_tag: str, target_langs: list[str], ours: set[str] = frozenset()) -> list[FoundSub]:
    vp = Path(video_path)
    out = []
    for p in P.find_sidecar_subs(vp):
        name = P.parse_sidecar_name(p, vp.stem)
        valid = True
        if name.lang and languages.script(name.lang) != "latin" and any(
            languages.same_language(name.lang, t) for t in target_langs
        ):
            # a '.he.srt' that is really English must not count as "already translated"
            valid = P.is_valid_sub_for(p, name.lang)
        out.append(
            FoundSub(
                kind="sidecar",
                path=str(p),
                lang=name.lang,
                caption=name.caption,
                fmt=p.suffix.lower().lstrip("."),
                created_by_us=str(p) in ours or (bool(our_tag) and our_tag.lower() in name.tags),
                valid=valid,
                size=_size(p),
            )
        )
    return out


def changed_on_disk(known: dict[int, tuple[str, dict[str, int | None], bool, int | None]]) -> list[int]:
    """Which titles have other files next to the video than we know of. ``known``: id -> (video, {subtitle: size},
    the video was missing, its size). Every folder is read once, however many episodes it has."""
    folders: dict[Path, dict[str, int] | None] = {}

    def listing(d: Path) -> dict[str, int] | None:
        if d not in folders:
            try:
                with os.scandir(d) as it:
                    folders[d] = {e.name: e.stat().st_size for e in it if e.is_file()}
            except OSError:
                folders[d] = None
        return folders[d]

    out = []
    for owner_id, (video, subs, was_missing, size) in known.items():
        vp = Path(video)
        here = listing(vp.parent)
        if not here:  # gone, unreachable, or empty like an unmounted disk
            continue
        if (vp.name not in here) != was_missing or (not was_missing and size is not None and here[vp.name] != size):
            out.append(owner_id)
            continue
        found = {d / n: s for d in P.sub_folders(vp) for n, s in (listing(d) or {}).items() if P.is_sidecar(n, vp.stem)}
        if found != {Path(p): s for p, s in subs.items()}:  # as paths: Windows does not tell Subs from subs
            out.append(owner_id)
    return out


async def scan_video(
    video_path: str | None, previous_sig: str | None, use_embedded: bool, our_tag: str, target_langs: list[str],
    ours: set[str] = frozenset(),
) -> ScanResult:
    if not video_path:
        return ScanResult(exists=False)
    try:
        st = await asyncio.to_thread(os.stat, video_path)
    except OSError:
        return ScanResult(exists=False)
    res = ScanResult(exists=True, size=st.st_size, mtime=st.st_mtime)
    res.sidecars = await asyncio.to_thread(scan_sidecars, video_path, our_tag, target_langs, ours)
    if use_embedded and res.sig != previous_sig:
        pr = await probe_mod.probe(video_path)
        if pr.error:
            res.probe_error = pr.error
            res.embedded = None if pr.error == "ffprobe_not_found" else []
        else:
            res.embedded = [
                FoundSub(
                    kind="embedded" if s.text_based else "image",
                    path=f"{video_path}{probe_mod.EMBEDDED_SEP}{s.index}",
                    lang=s.lang,
                    caption="forced" if s.forced else ("sdh" if s.sdh else "none"),
                    fmt=s.codec,
                    title=s.title,
                )
                for s in pr.subtitles
            ]
    return res


def replaced(owner: Movie | Episode, res: ScanResult) -> bool:
    """The video is another copy than the one scanned before (an upgrade): a different size on disk."""
    return res.exists and owner.file_size is not None and not owner.file_missing and owner.file_size != res.size


def apply_scan(owner: Movie | Episode, res: ScanResult, session: AsyncSession) -> None:
    """Replace the owner's subtitle rows with what the scan found."""
    owner.file_missing = not res.exists
    if not res.exists:
        return
    owner.file_size, owner.file_mtime = res.size, res.mtime
    keep_embedded = res.embedded is None
    for s in list(owner.subtitles):
        if s.kind == "sidecar" or not keep_embedded:
            owner.subtitles.remove(s)
    for f in res.sidecars + (res.embedded or []):
        owner.subtitles.append(
            Subtitle(
                kind=f.kind, path=f.path, lang=f.lang, caption=f.caption, fmt=f.fmt, title=f.title,
                created_by_us=f.created_by_us, valid=f.valid, size=f.size,
            )
        )
    if not keep_embedded:
        owner.scan_sig = res.sig
    owner.scanned_at = utcnow()


# ============================================================================ service
#: a sync that would drop this many titles at once stops and asks first
HOLD_MOVIES, HOLD_EPISODES, HOLD_SHARE = 5, 20, 0.25


def looks_wrong(existing: int, gone: int, floor: int) -> bool:
    """Too many titles vanished at once: more likely an outage or a wrong setting than a clean-out."""
    if existing and gone == existing:
        return True
    return gone > floor and gone > existing * HOLD_SHARE


def same_path(path: str) -> str:
    """One spelling per file, to see that two of them are the same."""
    return os.path.normcase(os.path.normpath(path))


async def drop_empty(session: AsyncSession) -> int:
    """Shows and seasons from a folder that have no episode left. Returns how many shows went."""
    full = select(Episode.season_id)
    mine = select(Show.id).where(Show.sonarr_id < 0)
    await session.flush()
    await session.execute(delete(Season).where(Season.show_id.in_(mine), Season.id.not_in(full)))
    gone = await session.execute(delete(Show).where(Show.sonarr_id < 0, Show.id.not_in(select(Episode.show_id))))
    return gone.rowcount or 0


def plural(count: int, word: str) -> str:
    return f"{count:,} {word}{'' if count == 1 else 's'}"


@dataclass
class SyncSummary:
    kind: str
    total: int = 0
    added: int = 0
    removed: int = 0
    new_episodes: int = 0
    missing_files: int = 0
    held: int = 0  # titles that vanished but were kept until the user confirms
    held_titles: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def message(self) -> str:
        word = "movie" if self.kind == "movies" else "show"
        parts = [f"{self.added} new"] if self.added else []
        if self.new_episodes:
            parts.append(plural(self.new_episodes, "new episode"))
        if self.removed:
            parts.append(f"{self.removed} deleted")
        if self.held:
            parts.append(f"{plural(self.held, 'title')} vanished and wait for your OK")
        if self.missing_files:
            parts.append(f"{plural(self.missing_files, 'file')} not found")
        return ", ".join(parts) if parts else f"nothing new, {plural(self.total, word)}"


class LibraryService:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        store: SettingsStore,
        http: httpx.AsyncClient | None = None,
    ):
        self.sessionmaker = sessionmaker
        self.store = store
        self.http = http
        self.scan_parallelism = 4
        self.journal = Journal(sessionmaker)
        self._locks = {"movies": asyncio.Lock(), "shows": asyncio.Lock()}
        self.on_upgrade: list = []  # called with (media_type, id) when a video was replaced by another copy
        self.on_scanned: list = []  # awaited with (session, owner) after each title's subtitles were scanned
        self.after_sync: list = []  # awaited after a sync or rescan was saved

    # ------------------------------------------------------------------ clients
    def radarr(self) -> RadarrClient | None:
        if not self.store.radarr_configured():
            return None
        return RadarrClient(self.store["radarr_url"], self.store["radarr_api_key"], client=self.http)

    def sonarr(self) -> SonarrClient | None:
        if not self.store.sonarr_configured():
            return None
        return SonarrClient(self.store["sonarr_url"], self.store["sonarr_api_key"], client=self.http)

    def bazarr(self) -> BazarrClient | None:
        if not self.store.bazarr_configured():
            return None
        return BazarrClient(self.store["bazarr_url"], self.store["bazarr_api_key"], client=self.http)

    async def mappings(self, session: AsyncSession | None = None) -> PathMappings:
        async def load(s: AsyncSession) -> PathMappings:
            rows = (await s.execute(select(PathMapping))).scalars().all()
            return PathMappings([(r.remote_prefix, r.local_prefix) for r in rows])

        if session is not None:
            return await load(session)
        async with self.sessionmaker() as s:
            return await load(s)

    def _scan_args(self) -> tuple[bool, str, list[str]]:
        return bool(self.store["use_embedded_subtitles"]), self.store["subtitle_tag"], self.store["target_languages"]

    async def _scan_many(
        self, session: AsyncSession, owners: list[Movie | Episode], force: bool = False, kind: str | None = None
    ) -> list[ScanResult]:
        use_embedded, tag, targets = self._scan_args()
        ours = await files.our_paths(session)
        done = 0
        sem = asyncio.Semaphore(self.scan_parallelism)

        async def one(o: Movie | Episode) -> ScanResult:
            async with sem:
                res = await scan_video(o.file_path, None if force else o.scan_sig, use_embedded, tag, targets, ours)
            nonlocal done
            done += 1
            if kind and (done % 10 == 0 or done == len(owners)):
                bus.publish("sync.progress", {"kind": kind, "done": done, "total": len(owners)})
            return res

        return await asyncio.gather(*(one(o) for o in owners))

    async def scan_into(self, session: AsyncSession, owners: list[Movie | Episode], kind: str | None) -> list[Movie | Episode]:
        """Scan these titles and save what is there. Returns the ones whose video is another copy now. The caller commits."""
        results = await self._scan_many(session, owners, kind=kind)
        upgraded = [o for o, res in zip(owners, results) if replaced(o, res)]
        for o, res in zip(owners, results):
            apply_scan(o, res, session)
            await files.check_owner(session, o)
            for hook in self.on_scanned:
                await hook(session, o)
        return upgraded

    # ------------------------------------------------------------------ movies
    async def sync_movies(self, only_radarr_id: int | None = None, confirm_removed: bool = False) -> SyncSummary:
        summary = SyncSummary("movies")
        client = self.radarr()
        if client is None:
            summary.errors.append("Radarr is not configured")
            return summary
        async with self._locks["movies"]:
            try:
                remote = [await client.movie(only_radarr_id)] if only_radarr_id else await client.movies()
            except ArrError as e:
                summary.errors.append(f"Radarr: {e}")
                return summary
            finally:
                await client.aclose()
            async with self.sessionmaker() as session:
                maps = await self.mappings(session)
                q = select(Movie).where(Movie.radarr_id == only_radarr_id if only_radarr_id else Movie.radarr_id > 0)
                in_folders = select(Movie).where(Movie.radarr_id < 0, Movie.file_path.is_not(None))
                by_path = {same_path(m.file_path): m for m in (await session.execute(in_folders)).scalars()}
                existing = {m.radarr_id: m for m in (await session.execute(q)).scalars()}
                seen: set[int] = set()
                touched: list[Movie] = []
                for rm in remote:
                    if not rm.file_path:
                        continue  # not downloaded yet
                    seen.add(rm.radarr_id)
                    new_local = maps.map(rm.file_path)
                    m = existing.get(rm.radarr_id)
                    if m is None and (m := by_path.pop(same_path(new_local), None)):
                        m.radarr_id, m.folder_id, m.folder_key = rm.radarr_id, None, None  # found in a folder before: Radarr's from now on
                    if m is None:
                        m = Movie(radarr_id=rm.radarr_id, include=bool(self.store["radarr_default_include"]), subtitles=[])
                        session.add(m)
                        summary.added += 1
                    m.title, m.sort_title, m.year = rm.title, rm.sort_title or rm.title.lower(), rm.year
                    m.tmdb_id, m.imdb_id, m.monitored, m.poster_url = rm.tmdb_id, rm.imdb_id, rm.monitored, rm.poster_url
                    if m.file_path != new_local:
                        m.scan_sig = None  # different file: re-probe
                    m.remote_path, m.file_path = rm.file_path, new_local
                    m.added_at = rm.file_added_at or rm.added_at
                    m.synced_at = utcnow()
                    touched.append(m)
                gone = [m for rid, m in existing.items() if rid not in seen]
                if not only_radarr_id and not confirm_removed and looks_wrong(len(existing), len(gone), HOLD_MOVIES):
                    summary.held, summary.held_titles = len(gone), [m.title for m in gone[:12]]
                else:
                    for m in gone:
                        await files.forget_owner(session, movie=m)
                        await session.delete(m)
                        summary.removed += 1
                await session.commit()  # reading the disk can take minutes: never hold the database meanwhile
                upgraded = [m.id for m in await self.scan_into(session, touched, None if only_radarr_id else "movies")]
                summary.missing_files = sum(1 for m in touched if m.file_missing)
                summary.total = len(touched) if only_radarr_id else len(seen)
                await session.commit()
        self._upgraded("movie", upgraded)
        await self._after_sync()
        bus.publish("library.changed", {"kind": "movies"})
        return summary

    # ------------------------------------------------------------------ shows
    async def sync_shows(self, only_sonarr_id: int | None = None, confirm_removed: bool = False) -> SyncSummary:
        summary = SyncSummary("shows")
        client = self.sonarr()
        if client is None:
            summary.errors.append("Sonarr is not configured")
            return summary
        async with self._locks["shows"]:
            try:
                series = [await client.series_one(only_sonarr_id)] if only_sonarr_id else await client.series()
                sem = asyncio.Semaphore(4)

                async def eps(sid: int):
                    async with sem:
                        return await client.episodes(sid)

                episode_lists = await asyncio.gather(*(eps(s.sonarr_id) for s in series))
            except ArrError as e:
                summary.errors.append(f"Sonarr: {e}")
                return summary
            finally:
                await client.aclose()

            async with self.sessionmaker() as session:
                maps = await self.mappings(session)
                q = select(Show).where(Show.sonarr_id == only_sonarr_id if only_sonarr_id else Show.sonarr_id > 0)
                shows = {s.sonarr_id: s for s in (await session.execute(q)).scalars()}
                in_folders = select(Episode).where(Episode.sonarr_id < 0, Episode.file_path.is_not(None))
                by_path = {same_path(e.file_path): e for e in (await session.execute(in_folders)).scalars()}
                default_include = bool(self.store["sonarr_default_include"])
                here = {e.sonarr_id for rep in episode_lists for e in rep if e.file_path}
                known = list(
                    await session.execute(
                        select(Episode.sonarr_id, Show.title).join(Show, Show.id == Episode.show_id)
                        .where(Show.sonarr_id.in_(list(shows)))
                    )
                )
                lost = [(eid, title) for eid, title in known if eid not in here]
                hold = not only_sonarr_id and not confirm_removed and looks_wrong(len(known), len(lost), HOLD_EPISODES)
                if hold:
                    summary.held, summary.held_titles = len(lost), sorted({t for _, t in lost})[:12]
                touched_eps: list[Episode] = []
                seen_series: set[int] = set()
                for rs, rep in zip(series, episode_lists):
                    with_files = [e for e in rep if e.file_path]
                    if not with_files:
                        continue
                    seen_series.add(rs.sonarr_id)
                    show = shows.get(rs.sonarr_id)
                    if show is None and (e := next((x for r in with_files if (x := by_path.get(same_path(maps.map(r.file_path))))), None)):
                        show = await session.get(Show, e.show_id)  # found in a folder before: Sonarr's from now on
                        if show and show.from_folder:
                            show.sonarr_id, show.folder_key = rs.sonarr_id, None
                        else:
                            show = None
                    if show is None:
                        show = Show(sonarr_id=rs.sonarr_id, include=default_include)
                        session.add(show)
                        summary.added += 1
                    show.title, show.sort_title, show.year = rs.title, rs.sort_title or rs.title.lower(), rs.year
                    show.tvdb_id, show.monitored, show.poster_url = rs.tvdb_id, rs.monitored, rs.poster_url
                    show.remote_path, show.added_at, show.synced_at = rs.path, rs.added_at, utcnow()
                    await session.flush()

                    seasons = {
                        s.number: s
                        for s in (await session.execute(select(Season).where(Season.show_id == show.id))).scalars()
                    }
                    episodes = {
                        e.sonarr_id: e
                        for e in (await session.execute(select(Episode).where(Episode.show_id == show.id))).scalars()
                    }
                    seen_eps: set[int] = set()
                    for re_ in with_files:
                        season = seasons.get(re_.season_number)
                        if season is None:
                            season = Season(show_id=show.id, number=re_.season_number, include=True)
                            session.add(season)
                            await session.flush()
                            seasons[re_.season_number] = season
                        season.monitored = rs.seasons.get(re_.season_number, True)
                        new_local = maps.map(re_.file_path)
                        ep = episodes.get(re_.sonarr_id)
                        if ep is None and (ep := by_path.pop(same_path(new_local), None)):
                            ep.sonarr_id, ep.show_id, ep.folder_id = re_.sonarr_id, show.id, None
                        if ep is None:
                            ep = Episode(sonarr_id=re_.sonarr_id, show_id=show.id, season_id=season.id, include=True, subtitles=[])
                            session.add(ep)
                            if rs.sonarr_id in shows:
                                summary.new_episodes += 1
                        seen_eps.add(re_.sonarr_id)
                        ep.season_id, ep.season_number, ep.episode_number = season.id, re_.season_number, re_.episode_number
                        ep.title, ep.air_date, ep.monitored = re_.title, re_.air_date, re_.monitored
                        if ep.file_path != new_local:
                            ep.scan_sig = None
                        ep.remote_path, ep.file_path = re_.file_path, new_local
                        ep.added_at, ep.synced_at = re_.file_added_at, utcnow()
                        touched_eps.append(ep)
                    if hold:
                        continue
                    for sid, ep in episodes.items():
                        if sid not in seen_eps and ep.sonarr_id not in seen_eps:
                            await files.forget_owner(session, episodes=[ep])
                            await session.delete(ep)
                    for num, season in seasons.items():
                        if not any(e.season_number == num for e in with_files):
                            await session.delete(season)
                for sid, show in shows.items():
                    if sid not in seen_series and not hold:
                        eps_gone = (await session.execute(select(Episode).where(Episode.show_id == show.id))).scalars()
                        await files.forget_owner(session, episodes=list(eps_gone))
                        await session.delete(show)
                        summary.removed += 1
                await drop_empty(session)
                await session.commit()  # reading the disk can take minutes: never hold the database meanwhile
                upgraded = [e.id for e in await self.scan_into(session, touched_eps, None if only_sonarr_id else "shows")]
                summary.missing_files = sum(1 for e in touched_eps if e.file_missing)
                summary.total = len(seen_series)
                await session.commit()
        self._upgraded("episode", upgraded)
        await self._after_sync()
        bus.publish("library.changed", {"kind": "shows"})
        return summary

    async def _after_sync(self) -> None:
        for hook in self.after_sync:
            try:
                await hook()
            except Exception:  # noqa: BLE001 - a follow-up never breaks the sync
                log.exception("after-sync step failed")

    def _upgraded(self, media_type: str, ids: list[int]) -> None:
        for i in ids:
            for hook in self.on_upgrade:
                hook(media_type, i)

    # ------------------------------------------------------------------ rescans
    async def rescan(
        self, movie_id: int | None = None, episode_id: int | None = None, force: bool = False, quiet: bool = False,
    ) -> None:
        async with self.sessionmaker() as session:
            owner: Movie | Episode | None = (
                await session.get(Movie, movie_id) if movie_id else await session.get(Episode, episode_id)
            )
            if owner is None:
                return
            (res,) = await self._scan_many(session, [owner], force=force)
            apply_scan(owner, res, session)
            await files.check_owner(session, owner)
            for hook in self.on_scanned:
                await hook(session, owner)
            await session.commit()
        await self._after_sync()
        if not quiet:
            bus.publish("library.changed", {"kind": "movies" if movie_id else "shows"})

    async def look(self, movie_id: int | None = None, show_id: int | None = None, episode_id: int | None = None) -> int:
        """Someone opened this title: scan again what changed in its folders. Only lists them, so it is quick.
        A folder that can't be read changes nothing: the NAS may be asleep, and that is for the sync to judge."""
        async with self.sessionmaker() as session:
            one = Episode.id == episode_id if episode_id else Episode.show_id == show_id
            q = select(Movie).where(Movie.id == movie_id) if movie_id else select(Episode).where(one)
            owners = [o for o in (await session.execute(q)).scalars() if o.file_path]
            known = {o.id: (o.file_path, {s.path: s.size for s in o.subtitles if s.kind == "sidecar"}, o.file_missing, o.file_size)
                     for o in owners}
        changed = await asyncio.to_thread(changed_on_disk, known)
        for i in changed:
            await self.rescan(movie_id=i if movie_id else None, episode_id=None if movie_id else i, quiet=True)
        if changed:
            bus.publish("library.changed", {"kind": "movies" if movie_id else "shows"})
        return len(changed)

    # ------------------------------------------------------------------ post-write notifications
    async def notify_written(self, movie_id: int | None, episode_id: int | None) -> None:
        """After writing a subtitle: re-index it and tell Bazarr (and the *arr) to rescan."""
        await self.rescan(movie_id=movie_id, episode_id=episode_id)
        async with self.sessionmaker() as session:
            movie = await session.get(Movie, movie_id) if movie_id else None
            ep = await session.get(Episode, episode_id) if episode_id else None
            show = await session.get(Show, ep.show_id) if ep else None
        bazarr = self.bazarr()
        if bazarr is not None:
            try:
                if movie and not movie.from_folder:  # Bazarr only knows what Radarr and Sonarr know
                    await bazarr.scan_movie(movie.radarr_id)
                elif show and not show.from_folder:
                    await bazarr.scan_series(show.sonarr_id)
            except ArrError as e:
                log.warning("Bazarr rescan failed: %s", e)
            finally:
                await bazarr.aclose()
        await self.tell_media_servers(movie, ep, show)

    def media_servers(self) -> list[mediaserver.PlexClient | mediaserver.JellyfinClient]:
        s = self.store
        return [cls(s[f"{k}_url"], s[f"{k}_api_key"], client=self.http)
                for k, cls in (("plex", mediaserver.PlexClient), ("jellyfin", mediaserver.JellyfinClient))
                if s[f"{k}_url"] and s[f"{k}_api_key"]]

    async def tell_media_servers(self, movie: Movie | None, ep: Episode | None, show: Show | None) -> None:
        """Plex and Jellyfin look at this title's folder again, so the new subtitle shows up now."""
        owner = movie or ep
        if owner is None or not owner.file_path:
            return
        folder = os.path.dirname(owner.file_path)
        remote = os.path.dirname(owner.remote_path or "") or None
        if movie:
            kind, tail = "movies", mediaserver.tail_of(folder, None, 1)
        else:
            kind, tail = "shows", mediaserver.tail_of(folder, show.remote_path if show else None, 2)
        for client in self.media_servers():
            await mediaserver.tell(client, kind, [p for p in (folder, remote) if p], tail)

    # ------------------------------------------------------------------ path mapping detection
    async def detect_mappings(self) -> dict:
        """Look at a few real file paths from Radarr/Sonarr and find where they live under media_dir."""
        media_dir = get_settings().media_dir
        samples: list[tuple[str, str]] = []  # (source, remote path)
        roots: dict[str, list[str]] = {}
        errors: list[str] = []
        radarr, sonarr = self.radarr(), self.sonarr()
        try:
            if radarr:
                try:
                    movies = [m for m in await radarr.movies() if m.file_path]
                    step = max(1, len(movies) // 5)
                    samples += [("radarr", m.file_path) for m in movies[::step][:5]]
                    roots["radarr"] = await radarr.root_folders()
                except ArrError as e:
                    errors.append(f"Radarr: {e}")
            if sonarr:
                try:
                    series = [s for s in await sonarr.series() if s.path]
                    step = max(1, len(series) // 5)
                    samples += [("sonarr", s.path) for s in series[::step][:5]]
                    roots["sonarr"] = await sonarr.root_folders()
                except ArrError as e:
                    errors.append(f"Sonarr: {e}")
        finally:
            for c in (radarr, sonarr):
                if c:
                    await c.aclose()

        proposals: dict[tuple[str, str], dict] = {}
        unmatched: list[dict] = []
        for source, remote in samples:
            found = await asyncio.to_thread(locate, remote, media_dir)
            if found is None:
                unmatched.append({"source": source, "remote_path": remote})
                continue
            key = found
            p = proposals.setdefault(
                key, {"remote_prefix": key[0], "local_prefix": key[1], "matched": 0, "sources": set()}
            )
            p["matched"] += 1
            p["sources"].add(source)
        out = []
        for p in proposals.values():
            p["sources"] = sorted(p["sources"])
            p["identity"] = p["remote_prefix"] == p["local_prefix"]
            out.append(p)
        out.sort(key=lambda p: -p["matched"])
        return {"proposals": out, "unmatched": unmatched, "sampled": len(samples), "root_folders": roots, "errors": errors}


def _remote_parts(remote: str) -> list[str]:
    r = remote.replace("\\", "/")
    if len(r) > 1 and r[1] == ":":  # drop Windows drive letter
        r = r[2:]
    return [x for x in r.split("/") if x]


def locate(remote: str, media_dir: Path) -> tuple[str, str] | None:
    """Find the (remote_prefix, local_prefix) pair under which ``remote`` exists locally.

    Tries the path as-is, then media_dir + progressively shorter tails of the remote path, so
    '/data/movies/X (2020)/x.mkv' with the share mounted at /media/movies gives
    ('/data/movies', '/media/movies') or ('/data', '/media').
    """
    if os.path.exists(remote):
        parts = _remote_parts(remote)
        return ("/" + parts[0], "/" + parts[0]) if parts else None
    parts = _remote_parts(remote)
    for i in range(len(parts)):
        tail = parts[i:]
        local = media_dir.joinpath(*tail)
        if local.exists():
            remote_prefix = "/" + "/".join(parts[:i]) if i else "/"
            return remote_prefix, str(PurePosixPath(media_dir.as_posix()))
    return None
