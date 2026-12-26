"""Radarr v3 connector."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .base import ArrClient, parse_arr_date, poster_of, web_picture


@dataclass
class RadarrMovie:
    radarr_id: int
    title: str
    sort_title: str
    year: int | None
    tmdb_id: int | None
    imdb_id: str | None
    monitored: bool
    poster_url: str | None
    added_at: datetime | None
    file_path: str | None  # as Radarr reports it (not mapped)
    file_added_at: datetime | None
    backdrop_url: str | None = None
    logo_url: str | None = None


class RadarrClient(ArrClient):
    @staticmethod
    def to_movie(m: dict) -> RadarrMovie:
        mf = m.get("movieFile") or {}
        path = mf.get("path") if m.get("hasFile") else None
        return RadarrMovie(
            radarr_id=int(m["id"]),
            title=m.get("title") or "?",
            sort_title=(m.get("sortTitle") or m.get("title") or "").lower(),
            year=m.get("year") or None,
            tmdb_id=m.get("tmdbId") or None,
            imdb_id=m.get("imdbId") or None,
            monitored=bool(m.get("monitored", True)),
            poster_url=poster_of(m.get("images")),
            backdrop_url=web_picture(m.get("images"), "fanart"),
            logo_url=web_picture(m.get("images"), "clearlogo"),
            added_at=parse_arr_date(m.get("added")),
            file_path=path,
            file_added_at=parse_arr_date(mf.get("dateAdded")),
        )

    async def movies(self) -> list[RadarrMovie]:
        return [self.to_movie(m) for m in (await self.get("/movie") or [])]

    async def movie(self, movie_id: int) -> RadarrMovie:
        return self.to_movie(await self.get(f"/movie/{movie_id}"))

    async def root_folders(self) -> list[str]:
        return [r["path"] for r in (await self.get("/rootfolder") or []) if r.get("path")]

    async def rescan(self, movie_id: int) -> None:
        await self.request("POST", "/command", json={"name": "RescanMovie", "movieId": movie_id})
