"""Which model to use, and why: best quality, best value and cheapest, out of the services that were added.

What counts, strongest first: your own blind tests (``blind.py``), how many lines needed a look on your library
(``StatTally``), then a published score and the price. It only recommends. Nothing here changes a setting.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..models import BlindTest, Episode, Movie, StatTally, TranslationRequest
from ..settings_store import SettingsStore
from .bulk import Bulk
from .credit import model_name

# BenchLM's multilingual category, read on 24 December 2026 (benchlm.ai/best/translation). It is a general language
# score, not a test of Hebrew or of subtitles: no published Hebrew test covered these versions at that time.
# The second value names the earlier version the score belongs to. A model that is not here has no published score.
SCORES: dict[str, tuple[float, str | None]] = {
    "claude-opus-5-5": (74.6, None), "claude-sonnet-5-5": (69.7, None), "claude-haiku-5-5": (56.1, None),
    "gpt-6-2-sol": (71.8, "GPT-6.1 Sol"), "gpt-6-1-terra": (62.2, "GPT-5.6 Terra"), "gpt-6-luna": (58.6, None),
    "gemini-3-8-flash": (66.2, None), "gemini-3-5-flash-lite": (48.0, None),
    "deepseek-v4-pro": (57.5, None), "grok-4-7": (59.2, "Grok 4.5"),
}
SCORE_SOURCE = "BenchLM, December 2026"

ENOUGH_LINES = 500  # of one model, before its own numbers say anything
ROUGH = 0.10  # more lines to check than this: not a best quality or best value
CHEAPER = 0.6  # best value costs at most this part of best quality
CLOSE = 0.75  # and has at least this part of its score
TEST_LINES = 30


def key(model: str) -> str:
    """The same model under different spellings: "anthropic/claude-sonnet-5.5" is "claude-sonnet-5-5"."""
    return model.rsplit("/", 1)[-1].lower().replace(".", "-")


@dataclass
class Candidate:
    service_id: int
    service: str
    model: str
    cost: float | None = None
    wins: int = 0  # blind tests it was picked in
    ties: int = 0  # of those: nobody could tell, and it was the cheapest one
    tests: int = 0
    files: int = 0
    lines: int = 0
    flagged: int = 0

    @property
    def score(self) -> float | None:
        return SCORES.get(key(self.model), (None, None))[0]

    @property
    def used(self) -> bool:
        return self.lines >= ENOUGH_LINES

    @property
    def rough(self) -> bool:
        return self.used and self.flagged / self.lines > ROUGH

    @property
    def name(self) -> str:
        return model_name(self.model) or self.model


def _times(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _percent(part: float) -> str:
    return "under 1%" if 0 < part < 0.01 else f"{round(part * 100)}%"


def _own(c: Candidate) -> list[str]:
    """What was seen here: the blind tests, and the lines that needed a look."""
    out = []
    if c.wins and c.wins == c.ties:
        out.append("In your blind test it sounded as good as the more expensive ones.")
    elif c.wins:
        out.append(f"You picked it in {c.wins} of {_times(c.tests, 'blind test')}.")
    elif c.tests:
        out.append("In your blind test you liked another one better." if c.tests == 1
                   else f"In {c.tests} blind tests you liked another one better.")
    if c.used:
        out.append(f"On your library {_percent(c.flagged / c.lines) if c.flagged else 'none'} of its lines needed a look, "
                   f"over {_times(c.files, 'title')}.")
    return out


def _scored(c: Candidate, best: bool) -> str:
    score, before = SCORES[key(c.model)]
    who = f"The version before it, {before}, has" if before else "It has"
    what = "the highest general language score of your models" if best else "a general language score"
    return f"{who} {what}: {score:g} ({SCORE_SOURCE})."


def recommend(candidates: list[Candidate]) -> list[dict]:
    """The picks, each with its labels and the reason. One model can be more than one of them."""
    seen: dict[str, Candidate] = {}
    for c in candidates:
        seen.setdefault(key(c.model), c)
    every = list(seen.values())
    if len(every) < 2:
        return []
    solid = [c for c in every if not c.rough] or every
    priced = [c for c in every if c.cost is not None]

    known = [c for c in solid if c.wins or c.score is not None]
    if known:
        quality = max(known, key=lambda c: (c.wins, c.wins / max(1, c.tests), c.score or 0))
    elif any(c.cost is not None for c in solid):
        quality = max((c for c in solid if c.cost is not None), key=lambda c: c.cost)
    else:
        return []
    cheapest = min(priced, key=lambda c: (c.cost, -(c.score or 0)), default=None)

    value = None
    if quality.cost is not None:
        near = [c for c in known if c is not quality and c.cost is not None and c.cost <= quality.cost * CHEAPER
                and (c.wins or quality.score is None or (c.score or 0) >= quality.score * CLOSE)]
        value = max(near, key=lambda c: (c.wins, c.score or 0), default=quality)

    top = max((c.score for c in every if c.score is not None), default=None)
    out: list[dict] = []
    for label, c in (("quality", quality), ("value", value), ("cheapest", cheapest)):
        if c is None:
            continue
        row = next((r for r in out if r["model"] == c.model), None)
        if row is None:
            row = {"service_id": c.service_id, "service": c.service, "model": c.model, "name": c.name, "labels": [],
                   "seen": "tested" if c.tests else "used" if c.used else "new", "reasons": _own(c)}
            out.append(row)
        row["labels"].append(label)
        less = 1 - c.cost / quality.cost if c.cost is not None and quality.cost else 0
        if label == "quality" and not c.wins:
            row["reasons"].append(
                _scored(c, c.score == top) if c.score is not None
                else "It's the most expensive of your models, which usually means the most capable. It has no published score.")
        elif label == "value" and c is not quality:
            row["reasons"].append(
                f"{round(less * 100)}% cheaper than {quality.name}"
                + (f", with a general language score of {c.score:g} against {quality.score:g}." if c.score and quality.score else "."))
        elif label == "cheapest" and "value" not in row["labels"] and "quality" not in row["labels"]:
            row["reasons"].append("The lowest price of your models" + (f", {round(less * 100)}% less than {quality.name}." if less >= 0.01 else "."))
    for r in out:
        r["why"] = " ".join(r.pop("reasons"))
    return out


class Advisor:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore, bulk: Bulk):
        self.sessionmaker = sessionmaker
        self.store = store
        self.bulk = bulk

    async def _candidates(self, session: AsyncSession, models: list[dict]) -> list[Candidate]:
        out = [Candidate(m["service_id"], m["service"], m["model"], m["cost_usd"]) for m in models]
        for model, files, lines, flagged in await session.execute(
            select(StatTally.model, func.sum(StatTally.files), func.sum(StatTally.lines), func.sum(StatTally.flagged))
            .group_by(StatTally.model)
        ):
            for c in out:
                if key(c.model) == key(model):
                    c.files, c.lines, c.flagged = c.files + files, c.lines + lines, c.flagged + flagged
        for t in (await session.execute(select(BlindTest).where(
                BlindTest.winner.is_not(None), BlindTest.target_lang.in_(self.store["target_languages"])))).scalars():
            took_part = {key(m["model"]) for m in json.loads(t.models_json)}
            for c in out:
                if key(c.model) in took_part:
                    c.tests += 1
                    if key(c.model) == key(t.winner):
                        c.wins += 1
                        c.ties += 1 if t.same else 0
        return out

    async def _same_show(self, session: AsyncSession, episode: Episode) -> tuple[str, int] | None:
        """The model most other episodes of this show were translated with."""
        row = (await session.execute(
            select(TranslationRequest.model, func.count(func.distinct(TranslationRequest.episode_id)).label("n"))
            .join(Episode, Episode.id == TranslationRequest.episode_id)
            .where(Episode.show_id == episode.show_id, Episode.id != episode.id, TranslationRequest.model.is_not(None),
                   TranslationRequest.status.in_(("completed", "needs_review")))
            .group_by(TranslationRequest.model).order_by(func.count(func.distinct(TranslationRequest.episode_id)).desc(),
                                                         func.max(TranslationRequest.id).desc()).limit(1)
        )).first()
        return (row[0], row[1]) if row else None

    async def for_title(self, owner: Movie | Episode, source_path: str | None) -> list[dict]:
        """Every model for this title with its price, and on some of them what they are recommended for."""
        source = next((s for s in owner.subtitles if s.path == source_path), None)
        models = await self.bulk.models(source, "movie" if isinstance(owner, Movie) else "episode")
        if not self.store["recommend_enabled"] or not models:
            return models
        async with self.sessionmaker() as session:
            picks = recommend(await self._candidates(session, models))
            show = await self._same_show(session, owner) if isinstance(owner, Episode) else None
        for m in models:
            pick = next((p for p in picks if (p["service_id"], p["model"]) == (m["service_id"], m["model"])), None)
            if pick:
                m |= {k: pick[k] for k in ("name", "labels", "why", "seen")}
            if show and key(show[0]) == key(m["model"]):
                m |= {"same_show": show[1], "name": model_name(m["model"]) or m["model"]}
        return models

    async def overview(self) -> dict:
        """For Settings: the picks with the price of a typical film, and what a blind test would cost."""
        film = await self.bulk.models(None, "movie")
        test = await self.bulk.models(None, "movie", lines=TEST_LINES)
        models = [{**m, "name": model_name(m["model"]) or m["model"], "test_usd": t["cost_usd"]} for m, t in zip(film, test, strict=True)]
        async with self.sessionmaker() as session:
            picks = recommend(await self._candidates(session, film)) if self.store["recommend_enabled"] else []
            tests = list((await session.execute(
                select(BlindTest).where(BlindTest.winner.is_not(None)).order_by(BlindTest.id.desc()).limit(10))).scalars())
        for p in picks:
            m = next(m for m in models if (m["service_id"], m["model"]) == (p["service_id"], p["model"]))
            p |= {"usual": m["usual"], "cost_usd": m["cost_usd"]}
        return {
            "picks": picks, "models": models, "test_lines": TEST_LINES,
            "tests": [{"id": t.id, "title": t.title, "winner": model_name(t.winner) or t.winner, "same": t.same,
                       "models": [model_name(m["model"]) or m["model"] for m in json.loads(t.models_json)],
                       "at": t.created_at.isoformat()} for t in tests],
        }
