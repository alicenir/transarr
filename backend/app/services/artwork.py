"""Posters and proper titles for the titles from a folder: from TMDB with the person's own free key, else from Plex or Jellyfin.

Without either, a title keeps the name from its file and a plain card. Pictures from Plex and Jellyfin are kept in
/config/posters, because their address only works with a key that must not reach the browser.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..config import get_settings, redact
from ..connectors.base import ArrClient, ArrError
from ..connectors.mediaserver import JellyfinClient, PlexClient
from ..connectors.tmdb import Found, TmdbClient, best
from ..models import Episode, Movie, Show
from ..settings_store import SettingsStore
from .naming import norm

log = logging.getLogger(__name__)
AGAIN = timedelta(days=7)  # a title without a poster is looked for again after this
LOCAL = "/api/posters/"
NAME = re.compile(r"^(movie|show)-\d+\.jpg$")
POSTER_MAX = 5_000_000


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def folder() -> Path:
    return get_settings().config_dir / "posters"


def local_file(url: str) -> Path | None:
    """The picture behind an address of ours; None for one on the internet."""
    name = url.removeprefix(LOCAL)
    return folder() / name if url.startswith(LOCAL) and NAME.match(name) else None


def sort_title(title: str) -> str:
    return re.sub(r"^(?:the|an?)\s+", "", title.lower()) or title.lower()


def _tidy(used: set[str]) -> None:
    """Pictures of titles that are gone."""
    if folder().is_dir():
        for p in folder().iterdir():
            if NAME.match(p.name) and LOCAL + p.name not in used:
                p.unlink(missing_ok=True)


@dataclass
class Item:
    """A movie or show in Plex or Jellyfin."""

    client: ArrClient
    kind: str
    title: str
    year: int | None
    picture: str | None  # path on that server
    files: set[str] = field(default_factory=set)
    ids: dict[str, str] = field(default_factory=dict)


def _tail(path: str) -> str:
    return PurePosixPath(path.replace("\\", "/")).name.lower()


async def _plex_items(c: PlexClient) -> list[Item]:
    out = []
    for lib in await c.libraries():
        if lib.kind not in ("movies", "shows"):
            continue
        data = await c.get(f"/library/sections/{lib.id}/all", includeGuids=1)
        for m in (data or {}).get("MediaContainer", {}).get("Metadata", []):
            ids = dict(g["id"].split("://", 1) for g in m.get("Guid") or [] if "://" in g.get("id", ""))
            files = {_tail(p["file"]) for x in m.get("Media", []) for p in x.get("Part", []) if p.get("file")}
            out.append(Item(c, "movie" if lib.kind == "movies" else "show", m.get("title", ""), m.get("year"), m.get("thumb"), files, ids))
    return out


async def _jellyfin_items(c: JellyfinClient) -> list[Item]:
    data = await c.get("/Items", Recursive="true", IncludeItemTypes="Movie,Series", Fields="Path,ProviderIds")
    return [
        Item(c, "movie" if d.get("Type") == "Movie" else "show", d.get("Name", ""), d.get("ProductionYear"),
             f"/Items/{d['Id']}/Images/Primary?maxWidth=500" if (d.get("ImageTags") or {}).get("Primary") else None,
             {_tail(d["Path"])} if d.get("Path") and d.get("Type") == "Movie" else set(),
             {k.lower(): str(v) for k, v in (d.get("ProviderIds") or {}).items()})
        for d in (data or {}).get("Items") or []
    ]


def _number(v: str | None) -> int | None:
    return int(v) if v and v.isdigit() else None


class Artwork:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore, http: httpx.AsyncClient | None = None):
        self.sessionmaker, self.store, self.http = sessionmaker, store, http

    def tmdb(self) -> TmdbClient | None:
        return TmdbClient(self.store["tmdb_api_key"], client=self.http) if self.store["tmdb_api_key"] else None

    def available(self) -> bool:
        return bool(self.store["tmdb_api_key"]) or self.store.plex_configured() or self.store.jellyfin_configured()

    async def _servers(self) -> list[Item]:
        items: list[Item] = []
        s = self.store
        for on, cls, k, read in ((s.plex_configured(), PlexClient, "plex", _plex_items), (s.jellyfin_configured(), JellyfinClient, "jellyfin", _jellyfin_items)):
            if not on:
                continue
            client = cls(s[f"{k}_url"], s[f"{k}_api_key"], client=self.http)
            try:
                items += await read(client)
            except (ArrError, httpx.HTTPError) as e:
                log.warning("%s: no posters: %s", client.name, redact(str(e)))
        return items

    async def fill(self, new_in: set[int] = frozenset()) -> int:
        """Look up titles that have no poster yet. `new_in`: shows that got new episodes, whose names are asked for too."""
        if not self.available():
            return 0
        old = utcnow() - AGAIN
        async with self.sessionmaker() as session:
            def waiting(model):  # noqa: ANN001, ANN202
                return or_(model.looked_up_at.is_(None), (model.poster_url.is_(None)) & (model.looked_up_at < old))

            movies = list((await session.execute(select(Movie).where(Movie.radarr_id < 0, waiting(Movie)))).scalars())
            shows = list((await session.execute(select(Show).where(Show.sonarr_id < 0, waiting(Show)))).scalars())
            tmdb = self.tmdb()
            sem = asyncio.Semaphore(4)
            refused = False

            async def ask(o: Movie | Show) -> tuple[bool, Found | None]:
                """(it was asked, the answer)"""
                nonlocal refused
                if tmdb is None or refused:
                    return False, None
                async with sem:
                    try:
                        return True, await self._ask(tmdb, o)
                    except (ArrError, httpx.HTTPError) as e:
                        refused = refused or "unauthorized" in str(e)
                        log.warning("TMDB: %s", redact(str(e)))
                        return False, None

            owners: list[Movie | Show] = [*movies, *shows]
            answers = await asyncio.gather(*(ask(o) for o in owners))
            left = [o for o, (_, f) in zip(owners, answers) if f is None or not f.poster_url]
            items = await self._servers() if left else []
            done = 0
            for o, (asked, f) in zip(owners, answers):
                if f:
                    self._take(o, f.title, f.year, f.tmdb_id, f.imdb_id, f.tvdb_id)
                    o.poster_url = f.poster_url or o.poster_url
                if (not f or not f.poster_url) and (item := self._match(items, o)):
                    if not f:
                        self._take(o, item.title, item.year, _number(item.ids.get("tmdb")), item.ids.get("imdb"), _number(item.ids.get("tvdb")))
                    if picture := await self._picture(item, "movie" if isinstance(o, Movie) else "show", o.id):
                        o.poster_url = picture
                if asked or tmdb is None:
                    o.looked_up_at = utcnow()
                done += bool(o.poster_url)
            await session.commit()
            if tmdb and not refused:
                with session.no_autoflush:  # asking takes a while: don't hold the database meanwhile
                    await self._episodes(session, tmdb, {s.id for s in shows} | set(new_in))
                await session.commit()
            used = {u for m in (Movie, Show) for u in (await session.execute(select(m.poster_url).where(m.poster_url.startswith(LOCAL)))).scalars()}
        await asyncio.to_thread(_tidy, used)
        return done

    @staticmethod
    async def _ask(tmdb: TmdbClient, o: Movie | Show) -> Found | None:
        kind = "movie" if isinstance(o, Movie) else "show"
        found = None
        if o.tmdb_id:
            return await tmdb.details(kind, o.tmdb_id)
        if isinstance(o, Movie) and o.imdb_id:
            found = await tmdb.by_other_id(kind, "imdb", o.imdb_id)
        elif isinstance(o, Show) and o.tvdb_id:
            found = await tmdb.by_other_id(kind, "tvdb", str(o.tvdb_id))
        found = found or best(await tmdb.search(kind, o.title, o.year), o.title, o.year)
        # Overseerr knows shows by their TVDB number, which only the details have
        return await tmdb.details(kind, found.tmdb_id) if found and kind == "show" else found

    @staticmethod
    def _take(o: Movie | Show, title: str, year: int | None, tmdb: int | None, imdb: str | None, tvdb: int | None) -> None:
        if title and not o.title_fixed:
            o.title, o.sort_title, o.year = title, sort_title(title), year or o.year
        o.tmdb_id = tmdb or o.tmdb_id
        if isinstance(o, Movie):
            o.imdb_id = imdb or o.imdb_id
        else:
            o.tvdb_id = tvdb or o.tvdb_id

    @staticmethod
    def _match(items: list[Item], o: Movie | Show) -> Item | None:
        if isinstance(o, Movie):
            if o.file_path and (hit := [i for i in items if _tail(o.file_path) in i.files]):
                return hit[0]
        kind = "movie" if isinstance(o, Movie) else "show"
        same = [i for i in items if i.kind == kind and norm(i.title) == norm(o.title)
                and (not o.year or not i.year or abs(i.year - o.year) <= 1)]
        return same[0] if len({i.year for i in same}) == 1 or (same and o.year) else None

    async def _picture(self, item: Item, kind: str, owner_id: int) -> str | None:
        if not item.picture:
            return None
        c = item.client
        try:
            r = await c.client.get(c.base_url + item.picture, headers={c.key_header: c.api_key, **c._headers()}, timeout=20)
        except httpx.HTTPError as e:
            log.warning("%s: no poster: %s", c.name, redact(str(e)))
            return None
        if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image/") or len(r.content) > POSTER_MAX:
            return None
        name = f"{kind}-{owner_id}.jpg"

        def save() -> None:
            folder().mkdir(parents=True, exist_ok=True)
            (folder() / name).write_bytes(r.content)

        await asyncio.to_thread(save)
        return LOCAL + name

    @staticmethod
    async def _episodes(session: AsyncSession, tmdb: TmdbClient, show_ids: set[int]) -> None:
        for show in (await session.execute(select(Show).where(Show.id.in_(show_ids), Show.sonarr_id < 0, Show.tmdb_id.is_not(None)))).scalars():
            nameless = select(Episode).where(Episode.show_id == show.id, or_(Episode.title.is_(None), Episode.air_date.is_(None)))
            by_season: dict[int, list[Episode]] = {}
            for e in (await session.execute(nameless)).scalars():
                by_season.setdefault(e.season_number, []).append(e)
            for season, eps in by_season.items():
                try:
                    names = await tmdb.episodes(show.tmdb_id, season)
                except (ArrError, httpx.HTTPError) as e:
                    log.info("TMDB: no names for season %d: %s", season, redact(str(e)))
                    continue
                for e in eps:
                    title, day = names.get(e.episode_number, (None, None))
                    e.title, e.air_date = e.title or title, e.air_date or day
