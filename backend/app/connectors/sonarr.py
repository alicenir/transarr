"""Sonarr v3/v4 connector."""
from __future__ import annotations

from .base import ArrClient, lang_names_to_codes
from .radarr import ArrMediaItem


class SonarrClient(ArrClient):
    async def series(self) -> list[dict]:
        return await self.get("/series") or []

    async def episodes_for_series(self, series: dict, only_episode_ids: set[int] | None = None) -> list[ArrMediaItem]:
        sid = int(series["id"])
        episodes = await self.get("/episode", seriesId=sid) or []
        files = {int(f["id"]): f for f in (await self.get("/episodefile", seriesId=sid) or [])}
        tvdb = series.get("tvdbId")
        out = []
        for ep in episodes:
            if only_episode_ids is not None and int(ep["id"]) not in only_episode_ids:
                continue
            f = files.get(int(ep.get("episodeFileId") or 0)) or {}
            mi = f.get("mediaInfo") or {}
            code = f"S{int(ep.get('seasonNumber', 0)):02d}E{int(ep.get('episodeNumber', 0)):02d}"
            out.append(
                ArrMediaItem(
                    media_type="episode",
                    arr_item_id=int(ep["id"]),
                    title=f"{series.get('title', '?')} {code} {ep.get('title') or ''}".strip(),
                    monitored=bool(series.get("monitored", True)) and bool(ep.get("monitored", True)),
                    has_file=bool(ep.get("hasFile")) and bool(f.get("path")),
                    file_path=f.get("path"),
                    external_id=f"tvdb:{tvdb}" if tvdb else None,
                    audio_langs=lang_names_to_codes(mi.get("audioLanguages")),
                    embedded_sub_langs=lang_names_to_codes(mi.get("subtitles")),
                    series_id=sid,
                )
            )
        return out

    async def episode(self, episode_id: int) -> dict:
        return await self.get(f"/episode/{episode_id}")

    async def all_episodes(self, only_episode_ids: set[int] | None = None) -> list[ArrMediaItem]:
        items: list[ArrMediaItem] = []
        if only_episode_ids:
            # targeted: resolve the owning series first to avoid walking the whole library
            series_ids = set()
            for eid in only_episode_ids:
                ep = await self.episode(eid)
                series_ids.add(int(ep["seriesId"]))
            for sid in series_ids:
                s = await self.get(f"/series/{sid}")
                items.extend(await self.episodes_for_series(s, only_episode_ids))
            return items
        for s in await self.series():
            items.extend(await self.episodes_for_series(s))
        return items
