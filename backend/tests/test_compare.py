"""Compare services on one scene: each answers the same lines; the subtitle is left alone; the cost is counted."""
from sqlalchemy import select

from app.config import encrypt_secret
from app.models import Service, StatDaily, TranslationRequest
from app.services.bulk import Scope

from .test_bulk import _library, _settle


async def _done(services, world):
    await _library(services, world, movies="A", episodes=0)
    await services.bulk.start(Scope(all_missing=True), "scene")
    services.translator.start()
    await _settle(services)
    async with services.sessionmaker() as s:
        s.add(Service(provider="openai_compat", name="Second", model="mock-2", base_url="http://llm.test/v1",
                      api_key_enc=encrypt_secret("llm-key-654321"), position=1, rpm_limit=0,
                      cost_per_1m_in=3.0, cost_per_1m_out=6.0))
        await s.commit()
        req = (await s.execute(select(TranslationRequest))).scalars().one()
        ids = list((await s.execute(select(Service.id).order_by(Service.position))).scalars())
    return req, ids


async def test_two_services_side_by_side(services, world, client):
    req, ids = await _done(services, world)
    before = (services.media / "movies" / "A" / "A.he.srt").read_bytes()
    calls = len(world.llm_calls)
    r = (await client.post(f"/api/requests/{req.id}/compare", json={"service_ids": ids, "start": 2, "count": 2})).json()
    assert [ln["position"] for ln in r["lines"]] == [2, 3]
    assert [s["name"] for s in r["services"]] == ["Mock LLM", "Second"]
    for s in r["services"]:
        assert s["error"] is None and set(s["texts"]) == {"2", "3"} and s["flagged"] == 0 and s["cost_usd"] > 0
    assert r["services"][1]["cost_usd"] > r["services"][0]["cost_usd"]
    assert len(world.llm_calls) == calls + 2
    assert [c["id"] for c in world.llm_calls[-1]["cues"]] == [2, 3]  # the scene, with its neighbours only as context
    assert (services.media / "movies" / "A" / "A.he.srt").read_bytes() == before
    async with services.sessionmaker() as s:
        assert sum(d.cost_usd for d in (await s.execute(select(StatDaily))).scalars()) >= r["cost_usd"]


async def test_a_failing_service_is_reported_not_raised(services, world, client):
    req, ids = await _done(services, world)
    world.llm_mode = "down"
    r = (await client.post(f"/api/requests/{req.id}/compare", json={"service_ids": ids[:1]})).json()
    assert r["services"][0]["error"] and r["services"][0]["texts"] == {}


async def test_switched_off(services, world, client):
    req, ids = await _done(services, world)
    await services.store.update({"compare_enabled": False})
    assert (await client.post(f"/api/requests/{req.id}/compare", json={"service_ids": ids})).status_code == 403
    assert (await client.post("/api/requests/999/compare", json={"service_ids": ids})).status_code in (403, 404)
