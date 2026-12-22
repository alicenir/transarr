"""Watching next first: what people are about to watch, or asked for, goes to the front of automation.

Sources (each optional): Plex On Deck, Jellyfin Next Up and Continue watching, Overseerr or Jellyseerr requests.
Videos are matched by file name, requests by TMDB or TVDB id. Nothing here translates by itself: automation still
applies its rules (delay, cap, existing files) to these titles before the rest.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath, PureWindowsPath

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..config import redact, register_secret
from ..connectors import mediaserver as ms
from ..connectors.base import ArrError
from ..models import Episode, Movie, Show, TaskState
from ..settings_store import SettingsStore

log = logging.getLogger(__name__)


def file_name(path: str) -> str:
    return (PureWindowsPath(path) if "\\" in path else PurePosixPath(path)).name.lower()


@dataclass
class Picked:
    movies: list[Movie] = field(default_factory=list)
    episodes: list[Episode] = field(default_factory=list)
    why: dict[str, str] = field(default_factory=dict)  # "movie:3" -> "Plex On Deck"


def match(upcoming: list[ms.Upcoming], movies: list[Movie], shows: list[Show], episodes: list[Episode], ahead: int) -> Picked:
    """Pure: the library's titles for these, in the order given. ``ahead``: episodes taken from each one on."""
    by_file = {file_name(o.file_path): o for o in [*movies, *episodes] if o.file_path}
    by_tmdb = {m.tmdb_id: m for m in movies if m.tmdb_id}
    by_tvdb = {s.tvdb_id: s for s in shows if s.tvdb_id}
    eps_of: dict[int, list[Episode]] = {}
    for e in sorted(episodes, key=lambda e: (e.season_number, e.episode_number)):
        if e.season_number > 0:  # specials are not "next"
            eps_of.setdefault(e.show_id, []).append(e)
    out = Picked()
    seen: set[str] = set()

    def add(o: Movie | Episode, why: str) -> None:
        key = f"{'movie' if isinstance(o, Movie) else 'episode'}:{o.id}"
        if key in seen:
            return
        seen.add(key)
        (out.movies if isinstance(o, Movie) else out.episodes).append(o)  # type: ignore[arg-type]
        out.why[key] = why

    for u in upcoming:
        if u.kind == "movie":
            o = by_file.get(file_name(u.file)) if u.file else by_tmdb.get(u.tmdb)
            if isinstance(o, Movie):
                add(o, u.source)
        elif u.kind == "episode" and u.file:
            o = by_file.get(file_name(u.file))
            if isinstance(o, Episode):
                run = eps_of.get(o.show_id, [])
                at = next((i for i, e in enumerate(run) if e.id == o.id), None)
                for e in run[at: at + max(1, ahead)] if at is not None else [o]:
                    add(e, u.source)
        elif u.kind == "show" and u.tvdb in by_tvdb:
            run = [e for e in eps_of.get(by_tvdb[u.tvdb].id, []) if not u.seasons or e.season_number in u.seasons]
            for e in run[: max(1, ahead) * 3]:  # the start of what was asked for
                add(e, u.source)
    return out


class WatchingNext:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore, http: httpx.AsyncClient):
        self.sessionmaker = sessionmaker
        self.store = store
        self.http = http

    async def _gather(self) -> list[ms.Upcoming]:
        s = self.store
        found: list[ms.Upcoming] = []
        jobs = []
        if s["next_plex"] and s["plex_url"] and s["plex_api_key"]:
            jobs.append(("Plex", lambda: ms.plex_on_deck(ms.PlexClient(s["plex_url"], s["plex_api_key"], client=self.http)), s["plex_api_key"]))
        if s["next_jellyfin"] and s["jellyfin_url"] and s["jellyfin_api_key"]:
            jobs.append(("Jellyfin", lambda: ms.jellyfin_next_up(ms.JellyfinClient(s["jellyfin_url"], s["jellyfin_api_key"], client=self.http)), s["jellyfin_api_key"]))
        if s["next_requests"] and s["overseerr_url"] and s["overseerr_api_key"]:
            since = (datetime.now(timezone.utc) - timedelta(days=int(s["next_request_days"]))).isoformat()
            jobs.append(("Overseerr", lambda: ms.OverseerrClient(s["overseerr_url"], s["overseerr_api_key"], client=self.http).requested(since), s["overseerr_api_key"]))
        for name, job, key in jobs:
            register_secret(key)
            try:
                found += await job()
            except (ArrError, httpx.HTTPError, ValueError, KeyError, TypeError) as e:
                log.warning("%s: could not read what is watched next: %s", name, redact(str(e)))
        return found

    async def pick(self, session: AsyncSession) -> Picked:
        if not self.store["next_enabled"]:
            return Picked()
        upcoming = await self._gather()
        if not upcoming:
            picked = Picked()
        else:
            movies = list((await session.execute(select(Movie))).scalars())
            shows = list((await session.execute(select(Show))).scalars())
            eps = list((await session.execute(select(Episode))).scalars())
            picked = match(upcoming, movies, shows, eps, int(self.store["next_episodes_ahead"]))
        state = await session.get(TaskState, "watching") or TaskState(name="watching")
        session.add(state)
        state.cursor_json = json.dumps({"at": datetime.now(timezone.utc).isoformat(), "titles": [
            {"key": k, "why": w} for k, w in picked.why.items()][:50]})
        return picked
