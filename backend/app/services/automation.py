"""Automatic translation: decide what to translate and queue it.

The same rules apply to the scheduled run, webhooks and the "translate missing" bulk action:
  included (movie / show+season+episode) · monitored (if skip_unmonitored) · video file found ·
  delay elapsed since the file was added · a target language is missing · a usable source exists ·
  the output file does not exist yet (we never overwrite automatically) · no active request for it ·
  no failure for the same output in the last 24 h.
The scheduled run walks the library round-robin with a cursor persisted in the database, so a
limited budget per run still reaches every item over time.
"""
from __future__ import annotations

import json
import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from .. import languages
from ..models import Episode, Movie, Season, Show, TaskState, TranslationRequest
from ..settings_store import SettingsStore
from .selection import has_forced, missing_targets, pick_forced_source, pick_source
from .listen import SoundSource, sound_ref
from .translator import ACTIVE, RequestSpec, Translator, create_request, output_path_for

log = logging.getLogger(__name__)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@dataclass
class Decision:
    specs: list[RequestSpec] = field(default_factory=list)
    reason: str | None = None  # why nothing was queued


@dataclass
class RunSummary:
    queued: int = 0
    checked: int = 0
    skipped: dict[str, int] = field(default_factory=dict)

    def skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1

    def message(self) -> str:
        top = ", ".join(f"{k}: {v}" for k, v in sorted(self.skipped.items(), key=lambda x: -x[1])[:4])
        if not self.queued:
            return "Nothing to translate" + (f" ({top})" if top else "")
        return f"{self.queued} title{'' if self.queued == 1 else 's'} queued" + (f" ({top})" if top else "")


def episode_title(show: Show, ep: Episode) -> str:
    t = f"{show.title} S{ep.season_number:02d}E{ep.episode_number:02d}"
    return f"{t} · {ep.title}" if ep.title else t


def movie_title(m: Movie) -> str:
    return f"{m.title} ({m.year})" if m.year else m.title


class Automation:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        store: SettingsStore,
        translator: Translator,
    ):
        self.sessionmaker = sessionmaker
        self.store = store
        self.translator = translator
        # the monthly budget: whether a translation started this way may begin now (set by main)
        self.allowed: Callable[[str], Awaitable[bool]] | None = None
        # watching next first: titles to look at before the rotation (set by main)
        self.first: Callable[[AsyncSession], Awaitable] | None = None
        # subtitles from the sound (set by main); can_listen is looked up before each round of decisions
        self.listener = None
        self.can_listen = False

    async def refresh_listen(self) -> None:
        self.can_listen = self.listener is not None and await self.listener.available()

    async def _allowed(self, trigger: str) -> bool:
        return self.allowed is None or await self.allowed(trigger)

    # ------------------------------------------------------------------ rules
    async def _blocked_outputs(self, session: AsyncSession) -> set[str]:
        """Outputs with an active request, or that failed in the last 24 h."""
        since = utcnow() - timedelta(hours=24)
        rows = await session.execute(
            select(TranslationRequest.output_path, TranslationRequest.status, TranslationRequest.completed_at).where(
                TranslationRequest.status.in_(ACTIVE + ("failed",))
            )
        )
        out = set()
        for path, status, completed in rows:
            if status in ACTIVE or (_aware(completed) or utcnow()) >= since:
                out.add(path)
        return out

    async def active_outputs(self, session: AsyncSession) -> set[str]:
        rows = await session.execute(select(TranslationRequest.output_path).where(TranslationRequest.status.in_(ACTIVE)))
        return set(rows.scalars())

    def decide(
        self,
        *,
        title: str,
        media_type: str,
        owner: Movie | Episode,
        included: bool,
        monitored: bool,
        delay_hours: int,
        blocked: set[str],
        respect_rules: bool = True,
        targets: list[str] | None = None,
        allow_overwrite: bool = False,
        source_path: str | None = None,
        options: dict | None = None,
        skip_blocked: bool = False,
    ) -> Decision:
        """respect_rules: include / monitored / delay. allow_overwrite: replace an existing output file."""
        s = self.store
        if respect_rules:
            if not included:
                return Decision(reason="excluded")
            if s["skip_unmonitored"] and not monitored:
                return Decision(reason="unmonitored")
        if not owner.file_path or owner.file_missing:
            return Decision(reason="file not found")
        if respect_rules and delay_hours > 0:
            added = _aware(owner.added_at) or (
                datetime.fromtimestamp(owner.file_mtime, timezone.utc) if owner.file_mtime else None
            )
            if added and utcnow() - added < timedelta(hours=delay_hours):
                return Decision(reason="waiting for delay")
        all_targets = s["target_languages"]
        wanted = targets or missing_targets(
            owner.subtitles, all_targets, s["first_target_only"], s["count_embedded_targets"]
        )
        d = Decision()

        def add(source, target: str) -> None:  # noqa: ANN001
            spec = RequestSpec(
                source_path=source.path,
                target_lang=target,
                title=title,
                media_type=media_type,
                movie_id=owner.id if media_type == "movie" else None,
                episode_id=owner.id if media_type == "episode" else None,
                video_path=owner.file_path,
                source_lang=source.lang,
                source_caption=source.caption,
                trigger="automation",
                options={k: v for k, v in (options or {}).items() if k != "watch" or source.caption != "forced"},
            )
            out = output_path_for(self.store, spec)
            if out in blocked and (respect_rules or skip_blocked):
                return
            if not allow_overwrite and os.path.exists(out):
                return
            d.specs.append(spec)

        source = None
        if wanted:
            if source_path == "sound":  # asked for on the title's page
                source = SoundSource(sound_ref(owner.file_path)) if self.can_listen else None
            elif source_path:
                source = next((x for x in owner.subtitles if x.path == source_path), None)
            else:
                source = pick_source(
                    owner.subtitles, s["source_languages"], all_targets, s["prefer_non_sdh_source"], s["use_embedded_subtitles"]
                )
                if source is None and self.can_listen and s["listen_mode"] == "auto":
                    source = SoundSource(sound_ref(owner.file_path))
            for target in wanted if source is not None else []:
                add(source, target)
        # lines in a third language get their own small file, when the source has one (off by default)
        if s["forced_enabled"] and not source_path:
            forced = pick_forced_source(owner.subtitles, s["source_languages"], s["use_embedded_subtitles"])
            for target in (targets or all_targets) if forced is not None else []:
                if not has_forced(owner.subtitles, target):
                    add(forced, target)
        if d.specs:
            return d
        if not wanted:
            d.reason = "already translated"
        elif source is None:
            d.reason = "no source subtitle" if source_path != "sound" else "cannot listen"
        else:
            d.reason = "already queued or output exists"
        return d

    async def _queue(self, session: AsyncSession, specs: list[RequestSpec], trigger: str) -> list[int]:
        ids = []
        for spec in specs:
            spec.trigger = trigger
            req, created = await create_request(session, self.store, spec)
            if created:
                await self.translator.enqueue(req.id)
                ids.append(req.id)
        return ids

    # ------------------------------------------------------------------ single items (webhooks, buttons)
    async def queue_movie(
        self,
        movie_id: int,
        trigger: str,
        respect_rules: bool = True,
        targets: list[str] | None = None,
        allow_overwrite: bool = False,
        source_path: str | None = None,
        options: dict | None = None,
        context_level: str | None = None,
    ) -> Decision:
        await self.refresh_listen()
        async with self.sessionmaker() as session:
            m = await session.get(Movie, movie_id)
            if m is None:
                return Decision(reason="not found")
            d = self.decide(
                title=movie_title(m), media_type="movie", owner=m,
                included=m.include, monitored=m.monitored,
                delay_hours=m.delay_hours if m.delay_hours is not None else self.store["movie_delay_hours"],
                blocked=await self._blocked_outputs(session), respect_rules=respect_rules, targets=targets,
                allow_overwrite=allow_overwrite, source_path=source_path, options=options,
            )
            for spec in d.specs:
                spec.context_level = context_level
            if d.specs and not await self._allowed(trigger):
                return Decision(reason="monthly budget reached")
            await self._queue(session, d.specs, trigger)
            return d

    async def queue_episode(
        self,
        episode_id: int,
        trigger: str,
        respect_rules: bool = True,
        targets: list[str] | None = None,
        allow_overwrite: bool = False,
        source_path: str | None = None,
        options: dict | None = None,
        context_level: str | None = None,
    ) -> Decision:
        await self.refresh_listen()
        async with self.sessionmaker() as session:
            ep = await session.get(Episode, episode_id)
            if ep is None:
                return Decision(reason="not found")
            show = await session.get(Show, ep.show_id)
            season = await session.get(Season, ep.season_id)
            assert show is not None and season is not None
            d = self.decide(
                title=episode_title(show, ep), media_type="episode", owner=ep,
                included=show.include and season.include and ep.include,
                monitored=show.monitored and ep.monitored,
                delay_hours=show.delay_hours if show.delay_hours is not None else self.store["show_delay_hours"],
                blocked=await self._blocked_outputs(session), respect_rules=respect_rules, targets=targets,
                allow_overwrite=allow_overwrite, source_path=source_path, options=options,
            )
            for spec in d.specs:
                spec.context_level = context_level
            if d.specs and not await self._allowed(trigger):
                return Decision(reason="monthly budget reached")
            await self._queue(session, d.specs, trigger)
            return d

    # ------------------------------------------------------------------ scheduled run
    async def run(self, budget: int | None = None) -> RunSummary:
        budget = budget or int(self.store["max_translations_per_run"])
        summary = RunSummary()
        if not await self._allowed("automation"):
            summary.skip("monthly budget reached")
            return summary
        await self.refresh_listen()
        async with self.sessionmaker() as session:
            state = await session.get(TaskState, "automation") or TaskState(name="automation")
            session.add(state)
            cursor = json.loads(state.cursor_json or "{}")
            blocked = await self._blocked_outputs(session)
            if self.first is not None:
                await self._run_first(session, await self.first(session), blocked, budget, summary)
            first = cursor.get("first", "movies")
            order = ["movies", "shows"] if first == "movies" else ["shows", "movies"]
            for kind in order:
                if summary.queued >= budget:
                    break
                if kind == "movies":
                    await self._run_movies(session, cursor, blocked, budget, summary)
                else:
                    await self._run_episodes(session, cursor, blocked, budget, summary)
            cursor["first"] = "shows" if first == "movies" else "movies"
            state.cursor_json = json.dumps(cursor)
            await session.commit()
        return summary

    async def _run_first(self, session, picked, blocked, budget, summary) -> None:  # noqa: ANN001
        """What people are about to watch: the same rules, ahead of the rotation; the cursor stays where it is."""
        if not picked.movies and not picked.episodes:
            return
        shows = {s.id: s for s in (await session.execute(select(Show))).scalars()}
        seasons = {s.id: s for s in (await session.execute(select(Season))).scalars()}
        for owner in [*picked.movies, *picked.episodes]:
            if summary.queued >= budget:
                break
            await session.refresh(owner, ["subtitles"])
            if isinstance(owner, Movie):
                d = self.decide(
                    title=movie_title(owner), media_type="movie", owner=owner, included=owner.include,
                    monitored=owner.monitored, blocked=blocked,
                    delay_hours=owner.delay_hours if owner.delay_hours is not None else self.store["movie_delay_hours"],
                )
            else:
                show, season = shows.get(owner.show_id), seasons.get(owner.season_id)
                if show is None or season is None:
                    continue
                d = self.decide(
                    title=episode_title(show, owner), media_type="episode", owner=owner,
                    included=show.include and season.include and owner.include,
                    monitored=show.monitored and owner.monitored, blocked=blocked,
                    delay_hours=show.delay_hours if show.delay_hours is not None else self.store["show_delay_hours"],
                )
            summary.checked += 1
            if not d.specs:
                continue
            specs = d.specs[: budget - summary.queued]
            ids = await self._queue(session, specs, "automation")
            blocked.update(output_path_for(self.store, spec) for spec in specs)  # the rotation won't count them again
            summary.queued += len(ids)

    async def _run_movies(self, session, cursor, blocked, budget, summary) -> None:  # noqa: ANN001
        movies = list((await session.execute(select(Movie).order_by(Movie.id))).scalars())
        start = cursor.get("movie", 0)
        ordered = [m for m in movies if m.id > start] + [m for m in movies if m.id <= start]
        default_delay = self.store["movie_delay_hours"]
        for m in ordered:
            if summary.queued >= budget:
                break
            summary.checked += 1
            cursor["movie"] = m.id
            d = self.decide(
                title=movie_title(m), media_type="movie", owner=m,
                included=m.include, monitored=m.monitored,
                delay_hours=m.delay_hours if m.delay_hours is not None else default_delay, blocked=blocked,
            )
            if not d.specs:
                summary.skip(d.reason or "skipped")
                continue
            ids = await self._queue(session, d.specs[: budget - summary.queued], "automation")
            summary.queued += len(ids)

    async def _run_episodes(self, session, cursor, blocked, budget, summary) -> None:  # noqa: ANN001
        shows = {s.id: s for s in (await session.execute(select(Show))).scalars()}
        seasons = {s.id: s for s in (await session.execute(select(Season))).scalars()}
        eps = list(
            (await session.execute(select(Episode).options(selectinload(Episode.subtitles)).order_by(Episode.id))).scalars()
        )
        start = cursor.get("episode", 0)
        ordered = [e for e in eps if e.id > start] + [e for e in eps if e.id <= start]
        default_delay = self.store["show_delay_hours"]
        for ep in ordered:
            if summary.queued >= budget:
                break
            show, season = shows.get(ep.show_id), seasons.get(ep.season_id)
            if show is None or season is None:
                continue
            summary.checked += 1
            cursor["episode"] = ep.id
            d = self.decide(
                title=episode_title(show, ep), media_type="episode", owner=ep,
                included=show.include and season.include and ep.include,
                monitored=show.monitored and ep.monitored,
                delay_hours=show.delay_hours if show.delay_hours is not None else default_delay, blocked=blocked,
            )
            if not d.specs:
                summary.skip(d.reason or "skipped")
                continue
            ids = await self._queue(session, d.specs[: budget - summary.queued], "automation")
            summary.queued += len(ids)


def describe_target(code: str) -> str:
    return languages.name(code)
