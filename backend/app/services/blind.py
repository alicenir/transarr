"""The blind test: a few models translate the same lines, the names stay hidden, and you say which one sounds best.

Which model is behind which letter never leaves the server before the choice. Nothing is written to a subtitle.
"""
from __future__ import annotations

import json
import random

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..models import BlindTest, TranslationLine
from .compare import Comparer
from .credit import model_name
from .translator import chosen_first, load_service_configs

LETTERS = "ABCD"
SAME = "same"


def passage(lines: list[TranslationLine], count: int, turn: int) -> int:
    """Where to start: the parts with the most talking come first, and every test of a title takes another one."""
    ordered = sorted((ln for ln in lines if ln.status != "passthrough"), key=lambda ln: ln.position)
    starts = list(range(0, max(1, len(ordered) - count + 1), count))
    starts.sort(key=lambda i: -sum(len(ln.source.split()) for ln in ordered[i:i + count]))
    return ordered[starts[turn % len(starts)]].position if ordered else 0


class BlindTests:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], comparer: Comparer):
        self.sessionmaker = sessionmaker
        self.comparer = comparer
        self.running = False

    async def start(self, request_id: int, models: list[tuple[int, str]], count: int) -> dict:
        models = list(dict.fromkeys(models))
        if len(models) < 2:
            raise ValueError("Choose at least two models.")
        if self.running:
            raise ValueError("A blind test is already running. Wait until it's done.")
        self.running = True
        try:
            return await self._start(request_id, models, count)
        finally:
            self.running = False

    async def _start(self, request_id: int, models: list[tuple[int, str]], count: int) -> dict:
        async with self.sessionmaker() as session:
            services = {c.id: c for c in await load_service_configs(session)}
            turn = (await session.execute(select(func.count()).select_from(BlindTest).where(BlindTest.request_id == request_id))).scalar() or 0
            lines = list((await session.execute(select(TranslationLine).where(TranslationLine.request_id == request_id))).scalars())
        if any(sid not in services for sid, _ in models):
            raise ValueError("One of these services was removed or switched off.")
        configs = [chosen_first([services[sid]], json.dumps({"pick": {"service": sid, "model": model}}))[0] for sid, model in models]
        req, picked, results, spent = await self.comparer.through(request_id, configs, passage(lines, count, turn), count)

        answered = [r for r in results if not r["error"]]
        failed = [r for r in results if r["error"]]
        if len(answered) < 2:
            raise ValueError("Fewer than two models answered, so there is nothing to compare. "
                             + " ".join(f"{model_name(r['model']) or r['model']}: {r['error']}" for r in failed))
        random.shuffle(answered)
        async with self.sessionmaker() as session:
            test = BlindTest(
                request_id=request_id, title=req.title, target_lang=req.target_lang, cost_usd=spent,
                models_json=json.dumps([{k: r[k] for k in ("id", "name", "model", "cost_usd", "flagged", "ms")} for r in answered]))
            session.add(test)
            await session.commit()
            test_id = test.id
        return {
            "id": test_id, "title": req.title, "target_lang": req.target_lang, "cost_usd": spent, "failed": len(failed),
            "letters": list(LETTERS[:len(answered)]),
            "lines": [{"position": ln.position, "start_ms": ln.start_ms, "source": ln.source,
                       "texts": {LETTERS[i]: (r["texts"].get(ln.position) or {}).get("text") for i, r in enumerate(answered)}}
                      for ln in picked],
        }

    async def choose(self, test_id: int, choice: str) -> dict:
        """Remember the answer and say who was who. The first answer counts: after it the names are known."""
        async with self.sessionmaker() as session:
            test = await session.get(BlindTest, test_id)
            if test is None:
                raise LookupError("That test is no longer there.")
            models = json.loads(test.models_json)
            if choice != SAME and choice not in LETTERS[:len(models)]:
                raise ValueError("Choose one of the letters.")
            if test.winner is None:
                test.same = choice == SAME
                best = min(models, key=lambda m: m["cost_usd"]) if test.same else models[LETTERS.index(choice)]
                test.winner = best["model"]  # when they sound the same, the cheaper one is the better buy
                await session.commit()
            return {
                "same": test.same,
                "models": [{"letter": LETTERS[i], "service_id": m["id"], "service": m["name"], "model": m["model"],
                            "name": model_name(m["model"]) or m["model"], "cost_usd": m["cost_usd"], "flagged": m["flagged"],
                            "winner": m["model"] == test.winner} for i, m in enumerate(models)],
            }

    async def forget(self) -> None:
        async with self.sessionmaker() as session:
            await session.execute(delete(BlindTest))
            await session.commit()
