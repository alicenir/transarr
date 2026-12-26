"""Serialisers shared by the routes: one place that decides what the UI sees for media and subtitles."""
from __future__ import annotations

from .. import languages
from ..models import Episode, Movie, Show, Subtitle, TranslationRequest
from ..services.selection import in_video, pick_source, target_state
from ..settings_store import SettingsStore


def iso(dt) -> str | None:  # noqa: ANN001
    return dt.isoformat() if dt else None


def subtitle_view(s: Subtitle) -> dict:
    return {
        "id": s.id,
        "kind": s.kind,
        "path": s.path,
        "lang": s.lang,
        "lang_name": languages.name(s.lang) if s.lang else "Unknown",
        "caption": s.caption,
        "fmt": s.fmt,
        "title": s.title,
        "created_by_us": s.created_by_us,
        "valid": s.valid,
        "rtl": languages.is_rtl(s.lang) if s.lang else False,
    }


def target_states(subs: list[Subtitle], store: SettingsStore, active: dict[str, TranslationRequest] | None = None) -> dict:
    """Per target language: have | invalid | forced_only | missing, plus an active request if any."""
    out = {}
    for t in store["target_languages"]:
        req = (active or {}).get(t)
        out[t] = {
            "state": target_state(subs, t, store["count_embedded_targets"]),
            "in_video": in_video(subs, t),
            "request": {"id": req.id, "status": req.status, "progress": req.progress, "flagged": req.flagged_lines}
            if req
            else None,
        }
    return out


def source_view(subs: list[Subtitle], store: SettingsStore) -> dict | None:
    s = pick_source(
        subs, store["source_languages"], store["target_languages"], store["prefer_non_sdh_source"],
        store["use_embedded_subtitles"],
    )
    return subtitle_view(s) if s else None


def movie_view(m: Movie, store: SettingsStore, active: dict[str, TranslationRequest] | None = None, full: bool = False) -> dict:
    d = {
        "id": m.id,
        "radarr_id": m.radarr_id,
        "from_folder": m.from_folder,
        "title": m.title,
        "year": m.year,
        "poster_url": m.poster_url,
        "monitored": m.monitored,
        "include": m.include,
        "delay_hours": m.delay_hours,
        "file_missing": m.file_missing,
        "added_at": iso(m.added_at),
        "subtitles": [subtitle_view(s) for s in sorted(m.subtitles, key=lambda s: (s.kind != "sidecar", s.lang or "zz"))],
        "targets": target_states(m.subtitles, store, active),
        "source": source_view(m.subtitles, store),
    }
    if full:
        d.update(
            file_path=m.file_path, remote_path=m.remote_path, imdb_id=m.imdb_id, tmdb_id=m.tmdb_id,
            scanned_at=iso(m.scanned_at), synced_at=iso(m.synced_at),
        )
    return d


def episode_view(e: Episode, store: SettingsStore, active: dict[str, TranslationRequest] | None = None) -> dict:
    return {
        "id": e.id,
        "sonarr_id": e.sonarr_id,
        "season_number": e.season_number,
        "episode_number": e.episode_number,
        "title": e.title,
        "air_date": e.air_date,
        "monitored": e.monitored,
        "include": e.include,
        "file_missing": e.file_missing,
        "file_path": e.file_path,
        "added_at": iso(e.added_at),
        "subtitles": [subtitle_view(s) for s in sorted(e.subtitles, key=lambda s: (s.kind != "sidecar", s.lang or "zz"))],
        "targets": target_states(e.subtitles, store, active),
        "source": source_view(e.subtitles, store),
    }


def show_view(s: Show, rollup: dict) -> dict:
    return {
        "id": s.id,
        "sonarr_id": s.sonarr_id,
        "from_folder": s.from_folder,
        "title": s.title,
        "year": s.year,
        "poster_url": s.poster_url,
        "monitored": s.monitored,
        "include": s.include,
        "delay_hours": s.delay_hours,
        "added_at": iso(s.added_at),
        **rollup,
    }
