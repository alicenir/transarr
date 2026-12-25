"""Bulk translation: what is included, estimate, order, spending limit, trial, pause, cancel."""
import asyncio
import os
import time

import httpx
import pytest
from sqlalchemy import select

from app.main import create_app
from app.models import Batch, LogEntry, Service, TranslationRequest
from app.services.bulk import Scope, tokens_for
from app.services.prices import prices_for

from .conftest import SRT_EN, make_video

HE = "1\n00:00:01,000 --> 00:00:03,000\nשלום לך, מה שלומך היום\n"


@pytest.fixture
async def client(services):
    app = create_app()
    app.state.services = services
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


async def _library(services, world, movies: str = "ABC", episodes: int = 2) -> None:
    for i, name in enumerate(movies, start=1):
        make_video(services.media / "movies" / name, name, {"en": SRT_EN.replace("testing", f"testing film {name}")})
        world.add_movie(i, name, f"/movies/{name}/{name}.mkv", added=f"2020-01-0{i}T00:00:00Z")
    eps = []
    for n in range(1, episodes + 1):
        make_video(services.media / "tv" / "Show", f"Show.S01E0{n}", {"en": SRT_EN})
        eps.append((1, n, f"/tv/Show/Show.S01E0{n}.mkv"))
    if eps:
        world.add_series(9, "Show", "/tv/Show", eps)
        await services.library.sync_shows()
    if movies:
        await services.library.sync_movies()


async def _settle(services, statuses=("done", "paused"), seconds: float = 10) -> Batch:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        async with services.sessionmaker() as s:
            b = (await s.execute(select(Batch).order_by(Batch.id.desc()))).scalars().first()
        if b.status in statuses and not services.translator._running:
            return b
        await asyncio.sleep(0.03)
    raise AssertionError(f"batch still {b.status}")


async def _requests(services) -> list[TranslationRequest]:
    async with services.sessionmaker() as s:
        return list((await s.execute(select(TranslationRequest).order_by(TranslationRequest.queue_order))).scalars())


async def test_file_names_of_this_library(services, world, client):
    """Hebrew is there as he.srt or he.hi.srt; the English original as en.srt or en.hi.srt."""
    cases = {
        "Plain": {"en": SRT_EN}, "Sdh": {"en.hi": SRT_EN}, "Both": {"en": SRT_EN, "en.hi": SRT_EN},
        "Done": {"en": SRT_EN, "he": HE}, "DoneSdh": {"en.hi": SRT_EN, "he.hi": HE},
    }
    for i, (name, subs) in enumerate(cases.items(), start=1):
        make_video(services.media / "movies" / name, name, subs)
        world.add_movie(i, name, f"/movies/{name}/{name}.mkv")
    await services.library.sync_movies()
    est = (await client.post("/api/bulk/estimate", json={"all_missing": True})).json()
    assert sorted(i["title"] for i in est["groups"][0]["items"]) == ["Both (2020)", "Plain (2020)", "Sdh (2020)"]
    assert est["skipped"] == {"already translated": 2}
    await services.bulk.start(Scope(all_missing=True), "scene")
    by_title = {r.title: r for r in await _requests(services)}
    assert by_title["Both (2020)"].source_path.endswith("Both.en.srt")
    assert by_title["Sdh (2020)"].source_path.endswith("Sdh.en.hi.srt")
    assert by_title["Sdh (2020)"].output_path.endswith("Sdh.he.hi.srt")  # it keeps the sound descriptions
    assert by_title["Both (2020)"].output_path.endswith("Both.he.srt")


async def test_estimate(services, world, client):
    await _library(services, world)
    est = (await client.post("/api/bulk/estimate", json={"all_missing": True})).json()
    assert est["titles"] == 5
    assert {g["key"]: g["count"] for g in est["groups"]}["movies"] == 3
    show = next(g for g in est["groups"] if g["kind"] == "show")
    assert show["name"] == "Show, season 1" and show["count"] == 2
    costs = [est["levels"][lv]["cost_usd"] for lv in ("quick", "scene", "full")]
    assert 0 < costs[0] < costs[1] < costs[2]
    less = (await client.post("/api/bulk/estimate", json={"all_missing": True, "exclude": [show["key"]]})).json()
    assert less["titles"] == 3 and less["lines"] < est["lines"] and len(less["groups"]) == 2  # still listed, switched off


async def test_only_the_shows_that_were_asked_for(services, world, client):
    """Translate all with TV chosen in the library: no movie may come along, it costs money."""
    await _library(services, world)
    show = next(i["id"] for i in (await client.get("/api/library/wall")).json()["items"] if i["kind"] == "show")
    est = (await client.post("/api/bulk/estimate", json={"shows": [show]})).json()
    assert [(g["kind"], g["count"]) for g in est["groups"]] == [("show", 2)]


async def test_estimate_without_prices_or_services_says_so(services, world, client):
    await _library(services, world, "A", 0)
    async with services.sessionmaker() as s:
        svc = (await s.execute(select(Service))).scalar_one()
        svc.cost_per_1m_in = svc.cost_per_1m_out = 0
        await s.commit()
    est = (await client.post("/api/bulk/estimate", json={"all_missing": True})).json()
    assert est["levels"]["scene"]["cost_usd"] is None and est["levels"]["scene"]["services"]


def test_known_models_have_a_price_without_typing_one():
    assert prices_for("anthropic", "claude-haiku-5-5", 0, 0) == (0.1, 0.5)
    assert prices_for("anthropic", "claude-haiku-5-5", 0.2, 0.9) == (0.2, 0.9)  # typed by hand wins
    assert prices_for("anthropic", "some-new-model", 0, 0) == prices_for("openai_compat", "llama", 0, 0) == (0, 0)


def test_a_real_film_costs_what_we_say():
    """1,300 lines with Claude Sonnet prices ($2 in, $10 out): cents, not dollars."""
    cost = {lv: sum(t / 1e6 * p for t, p in zip(tokens_for(1300, 1, lv, 40), (2, 10))) for lv in ("quick", "scene", "full")}
    assert 0.3 < cost["quick"] < cost["scene"] < cost["full"] < 1.5


async def test_whole_batch_in_order(services, world, client):
    await _library(services, world)
    r = await client.post("/api/bulk/start", json={"all_missing": True, "context_level": "quick", "order": "newest"})
    assert r.json()["total"] == 5
    assert services.store["context_level"] == "scene"  # one batch never changes what automation will cost
    titles = [x.title for x in await _requests(services)]
    assert titles[:3] == ["C (2020)", "B (2020)", "A (2020)"] and titles[3].startswith("Show S01E01")
    services.translator.start()
    batch = await _settle(services, ("done",))
    assert batch.finished_at and all(x.status == "completed" for x in await _requests(services))
    q = (await client.get("/api/queue")).json()
    assert q["batches"][0]["done"] == 5 and q["batches"][0]["spent_usd"] > 0 and not q["waiting"]
    r = await client.post("/api/bulk/start", json={"all_missing": True})
    assert r.status_code == 409  # nothing left


async def test_queue_and_estimate_agree_on_the_time(services, world, client):
    """The queue starts from the time shown before the batch began (the workers are not running here)."""
    await _library(services, world)
    levels = (await client.post("/api/bulk/estimate", json={"all_missing": True})).json()["levels"]
    await client.post("/api/bulk/start", json={"all_missing": True, "context_level": "full"})
    left = (await client.get("/api/queue")).json()["seconds_left"]
    assert left > 0 and abs(left - levels["full"]["seconds"]) <= 1


async def test_trial_pauses_after_one_title(services, world, client):
    await _library(services, world, "ABC", 0)
    await client.post("/api/bulk/start", json={"all_missing": True, "trial": True})
    services.translator.start()
    batch = await _settle(services, ("paused",))
    assert batch.paused_reason == "trial"
    assert sorted(x.status for x in await _requests(services)) == ["completed", "pending", "pending"]
    assert (await client.post("/api/queue/resume", json={})).status_code == 200
    await _settle(services, ("done",))


async def test_spending_limit_stops_and_keeps_the_work(services, world, client):
    await _library(services, world, "ABCD", 0)
    world.tokens = (100_000, 100_000)  # $0.30 a call at the mock prices
    services.translator.concurrency = 1
    await client.post("/api/bulk/start", json={"all_missing": True, "context_level": "quick", "cap_usd": 0.85})
    services.translator.start()
    batch = await _settle(services, ("paused",))
    view = (await client.get("/api/queue")).json()["batches"][0]
    assert batch.paused_reason == "cap" and 0.5 <= view["spent_usd"] <= 0.85
    assert (await client.post("/api/queue/resume", json={})).status_code == 409  # needs a new limit
    calls = sum(len(c.get("cues", [])) for c in world.llm_calls)
    assert (await client.post("/api/queue/resume", json={"cap_usd": 20})).status_code == 200
    await _settle(services, ("done",))
    assert all(x.status == "completed" for x in await _requests(services))
    assert sum(len(c.get("cues", [])) for c in world.llm_calls) == 28 and calls < 28  # no line paid for twice


async def test_a_dead_service_pauses_the_batch_instead_of_failing_all(services, world, client):
    await _library(services, world, "ABC", 0)
    world.llm_mode = "down"
    await client.post("/api/bulk/start", json={"all_missing": True})
    services.translator.start()
    batch = await _settle(services, ("paused",))
    assert batch.paused_reason == "service"
    assert all(r.progress == 0 and not r.done_lines for r in await _requests(services) if r.status == "pending")
    assert not [x for x in await _requests(services) if x.status == "failed"]
    async with services.sessionmaker() as s:
        fails = list((await s.execute(select(LogEntry).where(LogEntry.failure.is_(True)))).scalars())
    assert len(fails) == 1 and "Mock LLM" in fails[0].title and "llm-key" not in (fails[0].detail or "")
    world.llm_mode = "good"
    await client.post("/api/queue/resume", json={})
    await _settle(services, ("done",))
    assert (await client.get("/api/log")).json()["open_failures"] == 0


async def test_pause_continue_and_cancel(services, world, client):
    await _library(services, world, "ABC", 0)
    await client.post("/api/queue/pause")
    services.translator.start()
    await services.automation.queue_movie(1, "manual", respect_rules=False)
    await asyncio.sleep(0.2)
    assert not world.llm_calls
    q = (await client.get("/api/queue")).json()
    assert q["paused"] and len(q["waiting"]) == 1
    await client.post("/api/queue/resume", json={})
    for _ in range(200):
        if (await _requests(services))[0].status == "completed":
            break
        await asyncio.sleep(0.03)
    await client.post("/api/queue/pause")
    async with services.sessionmaker() as s:
        s.add(Batch(title="x", status="running", context_level="scene", total=1))
        await s.commit()
        bid = (await s.execute(select(Batch.id))).scalar_one()
    r = await client.post(f"/api/batches/{bid}/cancel")
    assert r.json()["stopped"] == 0
    assert (await client.post("/api/batches/99/cancel")).status_code == 404


async def test_cancelled_batch_starts_nothing_more(services, world, client):
    await _library(services, world, "ABC", 0)
    bid = (await client.post("/api/bulk/start", json={"all_missing": True})).json()["id"]
    assert (await client.post(f"/api/batches/{bid}/cancel")).json()["stopped"] == 3
    assert await services.translator.pick() is None
    assert {x.status for x in await _requests(services)} == {"cancelled"}


async def test_a_subtitle_that_appears_meanwhile_is_kept(services, world, client):
    await _library(services, world, "A", 0)
    await client.post("/api/bulk/start", json={"all_missing": True})
    (req,) = await _requests(services)
    with open(req.output_path, "w", encoding="utf-8") as fh:
        fh.write(HE)  # Bazarr was faster
    done = await services.translator.run(req.id)
    assert done.status == "completed"
    with open(req.output_path, encoding="utf-8") as fh:
        assert fh.read() == HE
    assert os.path.exists(req.output_path)
    items = (await client.get("/api/log")).json()["items"]
    assert any("kept the subtitle" in i["title"] for i in items)


async def test_single_requests_go_before_batches(services, world, client):
    await _library(services, world, "ABC", 1)
    await client.post("/api/bulk/start", json={"movies": [1, 2, 3]})
    await services.automation.queue_episode(1, "manual", respect_rules=False)
    first = await services.translator.pick()
    async with services.sessionmaker() as s:
        assert (await s.get(TranslationRequest, first)).episode_id == 1
