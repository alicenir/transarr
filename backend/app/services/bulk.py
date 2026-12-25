"""Bulk translation: collect what is missing, estimate lines, cost and time, start a batch.

Titles that already have a subtitle in the target language, or any file at the output path, are left out:
a batch never replaces anything.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..config import get_settings
from ..models import Batch, Episode, Movie, Season, Show, Subtitle, TranslationRequest
from ..settings_store import SettingsStore
from .automation import Automation, episode_title, movie_title
from .events import bus
from .journal import Journal
from .prices import PROVIDERS
from .router import ProviderConfig
from .translator import RequestSpec, Translator, chosen_first, create_request, load_service_configs

log = logging.getLogger(__name__)

BYTES_PER_LINE = {"srt": 72, "vtt": 72, "ass": 115, "ssa": 115}
TYPICAL_LINES = {"movie": 1300, "episode": 550}  # when the subtitle is inside the video file
LEVEL_NAMES = {"quick": "Quick", "scene": "Scene", "full": "Full story"}


@dataclass
class Scope:
    movies: list[int] = field(default_factory=list)
    shows: list[int] = field(default_factory=list)
    seasons: list[int] = field(default_factory=list)
    episodes: list[int] = field(default_factory=list)
    all_missing: bool = False
    exclude: list[str] = field(default_factory=list)  # group keys the user switched off


@dataclass
class Item:
    spec: RequestSpec
    lines: int
    added: datetime
    number: tuple[int, int] = (0, 0)


@dataclass
class Group:
    key: str
    name: str
    kind: str  # movies|show
    items: list[Item] = field(default_factory=list)

    @property
    def lines(self) -> int:
        return sum(i.lines for i in self.items)


def count_lines(source: Subtitle | None, media_type: str) -> int:
    if source is not None and source.size and source.kind == "sidecar":
        return max(1, round(source.size / BYTES_PER_LINE.get((source.fmt or "srt").lower(), 72)))
    return TYPICAL_LINES[media_type]


# ============================================================================ what it will cost (pure)
def tokens_for(lines: int, titles: int, level: str, batch_size: int) -> tuple[float, float]:
    """Rough (input, output) tokens at the full price. Refined with real costs once there are some."""
    batches = lines / max(1, batch_size) + titles
    context = {"quick": 5, "scene": 18, "full": 12}[level] * 22
    background = {"quick": 0, "scene": 250, "full": 900}[level]
    tokens_in = lines * 20 + batches * (950 + background + context)
    tokens_out = lines * (30 if level == "quick" else 44) + batches * 150
    if level == "full":  # one complete read per title
        tokens_in += lines * 14 + titles * 600
        tokens_out += titles * 4500
    return tokens_in, tokens_out


def cost_for(cfg: ProviderConfig | None, tokens: tuple[float, float]) -> float | None:
    if cfg is None or not (cfg.cost_per_1m_in or cfg.cost_per_1m_out):
        return None
    return tokens[0] / 1e6 * cfg.cost_per_1m_in + tokens[1] / 1e6 * cfg.cost_per_1m_out


def seconds_for(tokens_out: float, titles: int, level: str, parallel: int) -> float:
    reading = titles * 45 / max(1, get_settings().worker_concurrency) if level == "full" else 0
    return tokens_out / 90 / max(1, parallel) + reading + 5


def _aware(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime(2000, 1, 1, tzinfo=timezone.utc)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _seasons_text(numbers: set[int]) -> str:
    named = ["specials" if n == 0 else str(n) for n in sorted(numbers, key=lambda n: (n == 0, n))]
    if len(named) == 1:
        return "specials" if named[0] == "specials" else f"season {named[0]}"
    return "seasons " + ", ".join(named[:-1]) + " and " + named[-1]


# ============================================================================ service
class Bulk:
    def __init__(
        self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore, automation: Automation, translator: Translator
    ):
        self.sessionmaker = sessionmaker
        self.store = store
        self.automation = automation
        self.translator = translator
        self.journal = Journal(sessionmaker)

    async def collect(self, session: AsyncSession, scope: Scope) -> tuple[list[Group], dict[str, int]]:
        """Groups of titles that need a translation, and why others were left out."""
        skipped: dict[str, int] = {}
        blocked = await self.automation.active_outputs(session)
        await self.automation.refresh_listen()
        movies = Group("movies", "Movies", "movies")
        q = select(Movie).order_by(Movie.sort_title)
        if not scope.all_missing:
            q = q.where(Movie.id.in_(scope.movies))
        for m in (await session.execute(q)).scalars():
            if scope.all_missing and not m.include:
                continue
            self._add(movies, m, "movie", movie_title(m), blocked, skipped)
        groups = [movies] if movies.items else []

        eq = select(Episode, Show).join(Show, Show.id == Episode.show_id).join(Season, Season.id == Episode.season_id)
        if scope.all_missing or scope.shows:
            wanted = (Episode.include.is_(True)) & (Season.include.is_(True))
            wanted &= Show.include.is_(True) if scope.all_missing else Episode.show_id.in_(scope.shows)
            if scope.seasons or scope.episodes:
                wanted |= Episode.season_id.in_(scope.seasons) | Episode.id.in_(scope.episodes)
        else:
            wanted = Episode.season_id.in_(scope.seasons) | Episode.id.in_(scope.episodes)
        by_show: dict[int, Group] = {}
        rows = await session.execute(eq.where(wanted).order_by(Show.sort_title, Episode.season_number, Episode.episode_number))
        for ep, show in rows.unique():
            g = by_show.setdefault(show.id, Group(f"show:{show.id}", show.title, "show"))
            self._add(g, ep, "episode", episode_title(show, ep), blocked, skipped, (ep.season_number, ep.episode_number))
        for g in by_show.values():
            if g.items:
                g.name = f"{g.name}, {_seasons_text({i.number[0] for i in g.items})}"
                groups.append(g)
        return groups, skipped

    def _add(
        self, group: Group, owner: Movie | Episode, media_type: str, title: str, blocked: set[str], skipped: dict[str, int],
        number: tuple[int, int] = (0, 0),
    ) -> None:
        d = self.automation.decide(
            title=title, media_type=media_type, owner=owner, included=True, monitored=True, delay_hours=0, blocked=blocked,
            respect_rules=False, skip_blocked=True,
        )
        if not d.specs:
            reason = d.reason or "skipped"
            skipped[reason] = skipped.get(reason, 0) + 1
            return
        for spec in d.specs:
            source = next((s for s in owner.subtitles if s.path == spec.source_path), None)
            group.items.append(Item(spec, count_lines(source, media_type), _aware(owner.added_at), number))

    # ------------------------------------------------------------------ estimate
    async def _real_cost_per_line(self, session: AsyncSession, level: str, cfg: ProviderConfig) -> float | None:
        """What this model really cost here lately, if there is enough to go by."""
        since = datetime.now(timezone.utc) - timedelta(days=60)
        rows = (
            await session.execute(
                select(TranslationRequest.cost_usd, TranslationRequest.total_lines).where(
                    TranslationRequest.status.in_(("completed", "needs_review")),
                    TranslationRequest.context_level == level, TranslationRequest.model == cfg.model_name,
                    TranslationRequest.completed_at >= since, TranslationRequest.cost_usd > 0,
                )
            )
        ).all()
        lines = sum(r[1] for r in rows)
        return sum(r[0] for r in rows) / lines if len(rows) >= 2 and lines >= 1000 else None

    async def price(self, session: AsyncSession, lines: int, titles: int, level: str) -> dict:
        configs = await load_service_configs(session)
        first = configs[0] if configs else None
        tokens = tokens_for(lines, titles, level, int(self.store["batch_size"]))
        cost = cost_for(first, tokens)
        real = await self._real_cost_per_line(session, level, first) if first and cost is not None else None
        if real is not None:
            cost = real * lines
        workers = min(titles, self.translator.concurrency) or 1
        parallel = min(workers * get_settings().batch_parallelism, first.max_concurrency if first else 1)
        return {
            "cost_usd": round(cost, 4) if cost is not None else None,
            "from_real_costs": real is not None,
            "seconds": round(seconds_for(tokens[1], titles, level, parallel)),
            "services": [{"name": c.name, "model": c.model_name} for c in configs],
        }

    async def models(self, source: Subtitle | None, media_type: str, level: str | None = None, lines: int | None = None) -> list[dict]:
        """Every service and model this title could be translated with, and about what each would cost."""
        level = level or self.store["context_level"]
        lines = lines or count_lines(source, media_type)
        async with self.sessionmaker() as session:
            configs = await load_service_configs(session)
            if not configs:
                return []
            tokens = tokens_for(lines, 1, level, int(self.store["batch_size"]))
            guess = cost_for(configs[0], tokens)
            real = await self._real_cost_per_line(session, level, configs[0]) if guess else None
        ratio = real * lines / guess if real and guess else 1.0  # how far the guess was off here lately
        out = []
        for cfg in configs:
            known = next((p["models"] for p in PROVIDERS if p["id"] == cfg.vendor), [])
            for model in dict.fromkeys([cfg.model_name, *known]):
                cost = cost_for(chosen_first([cfg], json.dumps({"pick": {"service": cfg.id, "model": model}}))[0], tokens)
                out.append({"service_id": cfg.id, "service": cfg.name, "model": model, "usual": cfg is configs[0] and model == cfg.model_name,
                            "cost_usd": round(cost * ratio, 4) if cost is not None else None})
        return out

    async def estimate(self, scope: Scope) -> dict:
        async with self.sessionmaker() as session:
            groups, skipped = await self.collect(session, scope)
            chosen = [g for g in groups if g.key not in scope.exclude]
            lines, titles = sum(g.lines for g in chosen), sum(len(g.items) for g in chosen)
            levels = {lv: await self.price(session, lines, titles, lv) for lv in LEVEL_NAMES}
        return {
            "titles": titles,
            "lines": lines,
            "levels": levels,
            "skipped": skipped,
            "groups": [
                {
                    "key": g.key, "name": g.name, "kind": g.kind, "count": len(g.items), "lines": g.lines,
                    "items": [{"title": i.spec.title, "lines": i.lines} for i in g.items],
                }
                for g in groups
            ],
        }

    # ------------------------------------------------------------------ start
    @staticmethod
    def ordered(groups: list[Group], order: str) -> list[Item]:
        """Movies on their own; the episodes of a show stay together and in order."""
        units: list[list[Item]] = []
        for g in groups:
            units += [[i] for i in g.items] if g.kind == "movies" else [sorted(g.items, key=lambda i: i.number)]
        if order == "shortest":
            units.sort(key=lambda u: sum(i.lines for i in u) / len(u))
        else:
            units.sort(key=lambda u: max(i.added for i in u), reverse=order == "newest")
        return [i for u in units for i in u]

    async def start(
        self, scope: Scope, context_level: str, order: str = "newest", cap_usd: float | None = None, trial: bool = False
    ) -> Batch | None:
        async with self.sessionmaker() as session:
            groups, _ = await self.collect(session, scope)
            groups = [g for g in groups if g.key not in scope.exclude]
            items = self.ordered(groups, order)
            if not items:
                return None
            title = items[0].spec.title if len(items) == 1 else groups[0].name if len(groups) == 1 and groups[0].kind == "show" \
                else f"{len(items)} titles"
            batch = Batch(title=title, status="paused", context_level=context_level, cap_usd=cap_usd,
                          pause_after=1 if trial and len(items) > 1 else None, total=len(items))
            session.add(batch)
            await session.commit()
            added = 0
            for n, item in enumerate(items):
                item.spec.trigger, item.spec.context_level = "bulk", context_level
                item.spec.batch_id, item.spec.queue_order = batch.id, n
                item.spec.options["est_lines"] = item.lines  # until the file is read and the real number is known
                _, created = await create_request(session, self.store, item.spec)
                added += created
            batch.total, batch.status = added, "running"  # nothing starts before the whole batch is in
            await session.commit()
            await session.refresh(batch)
        cap = f", stops at ${cap_usd:g}" if cap_usd else ""
        await self.journal.note(f"Started {batch.title}", f"{LEVEL_NAMES[context_level]} context{cap}", "queue")
        bus.publish("batch.changed", {"id": batch.id, "status": "running"})
        if self.translator.paused:
            await self.translator.resume()
        await self.translator.enqueue()
        return batch


