"""Sonarr v3/v4 connector. Two calls per series (episodes + episode files): no N+1."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .base import ArrClient, parse_arr_date, poster_of, web_picture


@dataclass
class SonarrEpisode:
    sonarr_id: int
    season_number: int
    episode_number: int
    title: str | None
    air_date: str | None
    monitored: bool
    file_path: str | None
    file_added_at: datetime | None


@dataclass
class SonarrSeries:
    sonarr_id: int
    title: str
    sort_title: str
    year: int | None
    tvdb_id: int | None
    monitored: bool
    poster_url: str | None
    added_at: datetime | None
    path: str | None
    seasons: dict[int, bool] = field(default_factory=dict)  # season number -> monitored
    backdrop_url: str | None = None
    logo_url: str | None = None


class SonarrClient(ArrClient):
    @staticmethod
    def to_series(s: dict) -> SonarrSeries:
        return SonarrSeries(
            sonarr_id=int(s["id"]),
            title=s.get("title") or "?",
            sort_title=(s.get("sortTitle") or s.get("title") or "").lower(),
            year=s.get("year") or None,
            tvdb_id=s.get("tvdbId") or None,
            monitored=bool(s.get("monitored", True)),
            poster_url=poster_of(s.get("images")),
            backdrop_url=web_picture(s.get("images"), "fanart"),
            logo_url=web_picture(s.get("images"), "clearlogo"),
            added_at=parse_arr_date(s.get("added")),
            path=s.get("path"),
            seasons={int(x["seasonNumber"]): bool(x.get("monitored", True)) for x in s.get("seasons") or []},
        )

    async def series(self) -> list[SonarrSeries]:
        return [self.to_series(s) for s in (await self.get("/series") or [])]

    async def series_one(self, series_id: int) -> SonarrSeries:
        return self.to_series(await self.get(f"/series/{series_id}"))

    async def episodes(self, series_id: int) -> list[SonarrEpisode]:
        eps = await self.get("/episode", seriesId=series_id) or []
        files = {int(f["id"]): f for f in (await self.get("/episodefile", seriesId=series_id) or [])}
        out = []
        for ep in eps:
            f = files.get(int(ep.get("episodeFileId") or 0)) or {}
            out.append(
                SonarrEpisode(
                    sonarr_id=int(ep["id"]),
                    season_number=int(ep.get("seasonNumber", 0)),
                    episode_number=int(ep.get("episodeNumber", 0)),
                    title=ep.get("title"),
                    air_date=ep.get("airDate"),
                    monitored=bool(ep.get("monitored", True)),
                    file_path=f.get("path") if ep.get("hasFile") else None,
                    file_added_at=parse_arr_date(f.get("dateAdded")),
                )
            )
        return out

    async def episode_series_id(self, episode_id: int) -> int:
        return int((await self.get(f"/episode/{episode_id}"))["seriesId"])

    async def root_folders(self) -> list[str]:
        return [r["path"] for r in (await self.get("/rootfolder") or []) if r.get("path")]

    async def rescan(self, series_id: int) -> None:
        await self.request("POST", "/command", json={"name": "RescanSeries", "seriesId": series_id})
