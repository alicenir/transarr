"""The Movie Database: proper titles, posters and episode names. Only the title and year of a movie or show are sent."""
from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

import httpx

from ..config import register_secret
from ..services.naming import norm
from .base import ArrClient

POSTER = "https://image.tmdb.org/t/p/original"  # the page asks for the size it needs


@dataclass(frozen=True)
class Found:
    kind: str  # movie|show
    tmdb_id: int
    title: str
    year: int | None
    poster_url: str | None
    original: str = ""
    imdb_id: str | None = None
    tvdb_id: int | None = None
    backdrop_url: str | None = None

    def view(self) -> dict:
        return {"tmdb_id": self.tmdb_id, "title": self.title, "year": self.year, "poster_url": self.poster_url}


def _found(kind: str, d: dict) -> Found:
    day = d.get("release_date") or d.get("first_air_date") or ""
    ids = d.get("external_ids") or {}
    return Found(
        kind, int(d["id"]), d.get("title") or d.get("name") or "", int(day[:4]) if day[:4].isdigit() else None,
        POSTER + d["poster_path"] if d.get("poster_path") else None, d.get("original_title") or d.get("original_name") or "",
        ids.get("imdb_id") or d.get("imdb_id") or None, ids.get("tvdb_id") or None,
        POSTER + d["backdrop_path"] if d.get("backdrop_path") else None,
    )


def best(found: list[Found], title: str, year: int | None) -> Found | None:
    """The one that is surely meant. A wrong poster is worse than none, so a doubtful one is left out."""
    want = norm(title)

    def near(f: Found) -> bool:
        return year is None or (f.year is not None and abs(f.year - year) <= 1)

    same = [f for f in found if want in (norm(f.title), norm(f.original)) and near(f)]
    if same:
        return next((f for f in same if f.year == year), same[0])
    if year is None:
        return None
    alike = [f for f in found if f.year == year and SequenceMatcher(None, want, norm(f.title)).ratio() >= 0.85]
    return alike[0] if alike else None


class TmdbClient(ArrClient):
    api_prefix = "/3"
    name = "TMDB"

    def __init__(self, api_key: str, client: httpx.AsyncClient | None = None):
        super().__init__("https://api.themoviedb.org", api_key, client=client, timeout=15.0)
        register_secret(api_key)
        self._token = "." in self.api_key  # the long "read access token"; the short key goes in the address
        if self._token:
            self.key_header = "Authorization"

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"} if self._token else {}

    async def request(self, method: str, path: str, *, params: dict | None = None, json: Any = None, attempts: int = 3) -> Any:
        key = {} if self._token else {"api_key": self.api_key}
        return await super().request(method, path, params={**(params or {}), **key}, json=json, attempts=attempts)

    async def system_status(self) -> dict:
        await self.get("/authentication")
        return {"appName": "TMDB"}

    async def search(self, kind: str, title: str, year: int | None = None) -> list[Found]:
        where, when = ("/search/movie", "year") if kind == "movie" else ("/search/tv", "first_air_date_year")
        data = await self.get(where, query=title, **({when: year} if year else {}))
        found = [_found(kind, d) for d in (data or {}).get("results") or []]
        return found or (await self.search(kind, title) if year else [])  # the year in a file name can be off by one

    async def details(self, kind: str, tmdb_id: int) -> Found:
        return _found(kind, await self.get(f"/{'movie' if kind == 'movie' else 'tv'}/{tmdb_id}", append_to_response="external_ids"))

    async def by_other_id(self, kind: str, source: str, value: str) -> Found | None:
        data = await self.get(f"/find/{value}", external_source=f"{source}_id")
        rows = (data or {}).get("movie_results" if kind == "movie" else "tv_results") or []
        return _found(kind, rows[0]) if rows else None

    async def episodes(self, tmdb_id: int, season: int) -> dict[int, tuple[str | None, str | None]]:
        data = await self.get(f"/tv/{tmdb_id}/season/{season}")
        return {int(e["episode_number"]): (e.get("name") or None, e.get("air_date") or None) for e in (data or {}).get("episodes") or []}
