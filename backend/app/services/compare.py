"""Compare services on one scene: the same lines, with the same context and names, through each chosen service.

Nothing is written to the subtitle. What it costs is counted under today, so the monthly budget sees it.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..config import redact
from ..models import Episode, StatDaily, TranslationLine, TranslationRequest
from ..settings_store import SettingsStore
from .glossary import load_glossary
from .router import AdapterRegistry, BatchCue, ProviderConfig, ProviderError, Usage
from .translator import load_service_configs

MAX_LINES = 30


def scene(lines: list[TranslationLine], start: int, count: int) -> tuple[list[TranslationLine], list[TranslationLine]]:
    """(the lines to translate, every line for context), from the line at ``start`` on."""
    ordered = sorted((ln for ln in lines if ln.status != "passthrough"), key=lambda ln: ln.position)
    i = next((k for k, ln in enumerate(ordered) if ln.position >= start), len(ordered))
    return ordered[i:i + max(1, min(count, MAX_LINES))], ordered


class Comparer:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore, registry: AdapterRegistry,
                 allowed=None):  # noqa: ANN001
        self.sessionmaker = sessionmaker
        self.store = store
        self.registry = registry
        self.allowed = allowed  # budget check: awaited with the trigger, True to go on

    async def run(self, request_id: int, service_ids: list[int], start: int, count: int) -> dict:
        async with self.sessionmaker() as session:
            configs = [c for c in await load_service_configs(session) if c.id in service_ids]
        _, picked, results, spent = await self.through(request_id, configs, start, count)
        return {
            "lines": [{"position": ln.position, "start_ms": ln.start_ms, "source": ln.source, "now": ln.target} for ln in picked],
            "services": results, "cost_usd": spent,
        }

    async def through(self, request_id: int, configs: list[ProviderConfig], start: int,
                      count: int) -> tuple[TranslationRequest, list[TranslationLine], list[dict], float]:
        """The same lines through each of these: (the request, the lines, an answer each, what it cost)."""
        if not self.store["compare_enabled"]:
            raise PermissionError("Comparing services is switched off in Settings.")
        if self.allowed is not None and not await self.allowed("manual"):
            raise PermissionError("The monthly budget is used up.")
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, request_id)
            if req is None:
                raise LookupError("request not found")
            lines = list((await session.execute(
                select(TranslationLine).where(TranslationLine.request_id == req.id))).scalars())
            picked, ordered = scene(lines, start, count)
            if not picked:
                raise ValueError("There are no lines to compare there.")
            if not configs:
                raise ValueError("Choose at least one service.")
            show_id = None
            if req.episode_id and (ep := await session.get(Episode, req.episode_id)):
                show_id = ep.show_id
            glossary = await load_glossary(session, req.target_lang, show_id=show_id, movie_id=req.movie_id)

        lookup = {ln.position: BatchCue(ln.position, ln.source, max(0, ln.end_ms - ln.start_ms)) for ln in ordered}
        cues = [lookup[ln.position] for ln in picked]
        order = [ln.position for ln in ordered]
        results = await asyncio.gather(*(self._one(cfg, req.target_lang, req.source_lang, cues, lookup, order, glossary)
                                         for cfg in configs))
        spent = round(sum(r["cost_usd"] for r in results), 6)
        if spent:
            async with self.sessionmaker() as session:
                day = datetime.now().astimezone().strftime("%Y-%m-%d")
                row = await session.get(StatDaily, day)
                if row is None:
                    row = StatDaily(date=day, files=0, lines=0, characters=0, cost_usd=0.0)
                    session.add(row)
                row.cost_usd = round(row.cost_usd + spent, 6)
                await session.commit()
        return req, picked, results, spent

    async def _one(self, cfg: ProviderConfig, target: str, source_lang: str | None, cues: list[BatchCue],
                   lookup: dict[int, BatchCue], order: list[int], glossary) -> dict:  # noqa: ANN001
        s = self.store
        router = self.registry.router_for([cfg], target, primary_retries=0, fallback_retries=0,
                                          leak_threshold=s["leak_threshold"], max_line_chars=s["max_line_chars"],
                                          custom_instructions=s["custom_instructions"])
        usage = Usage()
        t0 = time.monotonic()
        base = {"id": cfg.id, "name": cfg.name, "model": cfg.model_name}
        try:
            out = await router.translate_cues(cues, lookup, order, source_lang, glossary, usage,
                                              s["context_before"], s["context_after"])
        except ProviderError as e:
            return {**base, "error": redact(str(e)), "texts": {}, "flagged": 0, "cost_usd": usage.cost_usd, "ms": 0}
        texts = {c.id: {"text": out[c.id].text, "flagged": out[c.id].status == "flagged"} for c in cues if c.id in out}
        failed = router.errors.get(cfg.id)
        if failed and not any(t["text"] for t in texts.values()):
            return {**base, "error": redact(str(failed)), "texts": {}, "flagged": 0, "cost_usd": usage.cost_usd, "ms": 0}
        return {**base, "error": None, "texts": texts, "flagged": sum(1 for t in texts.values() if t["flagged"]),
                "cost_usd": round(usage.cost_usd, 6), "ms": int((time.monotonic() - t0) * 1000)}
