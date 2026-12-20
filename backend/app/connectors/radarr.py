"""Radarr v3 connector."""
from __future__ import annotations

from dataclasses import dataclass, field

from .base import ArrClient, lang_names_to_codes


@dataclass
class ArrMediaItem:
    """Normalised movie/episode as reported by Radarr/Sonarr (paths NOT yet remapped)."""

    media_type: str  # movie|episode
    arr_item_id: int
    title: str
    monitored: bool
    has_file: bool
    file_path: str | None
    external_id: str | None  # tmdb:123 | tvdb:456 (series id for episodes -> glossary lookup)
    audio_langs: list[str] = field(default_factory=list)
    embedded_sub_langs: list[str] = field(default_factory=list)
    series_id: int | None = None


class RadarrClient(ArrClient):
    @staticmethod
    def to_item(m: dict) -> ArrMediaItem:
        mf = m.get("movieFile") or {}
        mi = mf.get("mediaInfo") or {}
        year = m.get("year")
        title = f"{m.get('title', '?')} ({year})" if year else m.get("title", "?")
        tmdb = m.get("tmdbId")
        return ArrMediaItem(
            media_type="movie",
            arr_item_id=int(m["id"]),
            title=title,
            monitored=bool(m.get("monitored", True)),
            has_file=bool(m.get("hasFile")) and bool(mf.get("path")),
            file_path=mf.get("path"),
            external_id=f"tmdb:{tmdb}" if tmdb else None,
            audio_langs=lang_names_to_codes(mi.get("audioLanguages")),
            embedded_sub_langs=lang_names_to_codes(mi.get("subtitles")),
        )

    async def movies(self) -> list[ArrMediaItem]:
        return [self.to_item(m) for m in (await self.get("/movie") or [])]

    async def movie(self, movie_id: int) -> ArrMediaItem:
        return self.to_item(await self.get(f"/movie/{movie_id}"))
