"""Bazarr connector: Hebrew 'wanted' lookup and post-write disk scans."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..services.parser import normalize_lang
from .base import ArrClient


@dataclass
class BazarrWanted:
    movies: set[int] = field(default_factory=set)  # radarrId with missing Hebrew
    episodes: set[int] = field(default_factory=set)  # sonarrEpisodeId with missing Hebrew


def _missing_has_hebrew(item: dict) -> bool:
    for m in item.get("missing_subtitles") or []:
        if isinstance(m, dict):
            codes = [m.get("code2"), m.get("code3"), m.get("code3b"), m.get("name")]
        else:  # older Bazarr: list of strings like "he" or "he:forced"
            codes = [str(m).split(":")[0]]
        if any(normalize_lang(c) == "he" for c in codes if c):
            return True
    return False


class BazarrClient(ArrClient):
    api_prefix = "/api"
    key_header = "X-API-KEY"

    async def wanted(self) -> BazarrWanted:
        w = BazarrWanted()
        movies = await self.get("/movies/wanted", start=0, length=-1) or {}
        for it in movies.get("data", []):
            if _missing_has_hebrew(it) and it.get("radarrId") is not None:
                w.movies.add(int(it["radarrId"]))
        eps = await self.get("/episodes/wanted", start=0, length=-1) or {}
        for it in eps.get("data", []):
            if _missing_has_hebrew(it) and it.get("sonarrEpisodeId") is not None:
                w.episodes.add(int(it["sonarrEpisodeId"]))
        return w

    async def scan_movie(self, radarr_id: int) -> None:
        await self.request("PATCH", "/movies", params={"radarrid": radarr_id, "action": "scan-disk"})

    async def scan_series(self, series_id: int) -> None:
        await self.request("PATCH", "/series", params={"seriesid": series_id, "action": "scan-disk"})
