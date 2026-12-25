"""Model recommendations: who gets which label and why, and the blind test that can overrule the published scores."""
import json

from sqlalchemy import select

from app.config import encrypt_secret
from app.models import BlindTest, Service, StatDaily, StatTally, TranslationLine, TranslationRequest
from app.services.advice import SCORES, Candidate, key, recommend
from app.services.blind import passage
from app.services.bulk import Scope
from app.services.prices import PROVIDERS

from .test_bulk import _library, _settle


def _all(provider: str, **changes) -> list[Candidate]:
    p = next(p for p in PROVIDERS if p["id"] == provider)
    return [Candidate(1, p["name"], m, p["prices"][m]["in"] + p["prices"][m]["out"], **changes.get(key(m).replace("-", "_"), {}))
            for m in p["models"]]


def _labels(picks):
    return {label: p["model"] for p in picks for label in p["labels"]}


# ---------------------------------------------------------------- who is recommended (pure)
def test_three_picks_from_published_scores():
    picks = recommend(_all("anthropic"))
    assert _labels(picks) == {"quality": "claude-opus-5-5", "value": "claude-sonnet-5-5", "cheapest": "claude-haiku-5-5"}
    assert all(p["seen"] == "new" for p in picks)
    why = {p["model"]: p["why"] for p in picks}
    assert "highest general language score of your models: 74.6 (BenchLM" in why["claude-opus-5-5"]
    assert why["claude-sonnet-5-5"].startswith("50% cheaper than Claude Opus 5.5") and "69.7 against 74.6" in why["claude-sonnet-5-5"]
    assert "98% less than Claude Opus 5.5" in why["claude-haiku-5-5"]


def test_a_score_of_an_earlier_version_says_so():
    best = next(p for p in recommend(_all("openai")) if "quality" in p["labels"])
    assert best["model"] == "gpt-6.2-sol" and "The version before it, GPT-6.1 Sol" in best["why"]


def test_every_score_belongs_to_a_listed_model():
    assert set(SCORES) <= {key(m) for p in PROVIDERS for m in p["models"]}


def test_every_provider_gives_sensible_picks():
    for p in PROVIDERS:
        picks = recommend(_all(p["id"]))
        assert bool(picks) == (len(p["models"]) > 1), p["id"]
        if picks:
            assert set(_labels(picks)) == {"quality", "value", "cheapest"}
            assert all(x["why"] for x in picks), picks


def test_your_choice_beats_the_scores():
    picks = recommend(_all("anthropic", claude_haiku_5_5={"wins": 2, "tests": 2}, claude_opus_5_5={"tests": 2}))
    assert _labels(picks) == dict.fromkeys(("quality", "value", "cheapest"), "claude-haiku-5-5")
    assert picks[0]["seen"] == "tested" and "You picked it in 2 of 2 blind tests." in picks[0]["why"]


def test_nobody_could_tell_is_said_as_it_was():
    picks = recommend(_all("anthropic", claude_haiku_5_5={"wins": 1, "ties": 1, "tests": 1}, claude_opus_5_5={"tests": 1}))
    assert "sounded as good as the more expensive ones" in picks[0]["why"] and "You picked it" not in picks[0]["why"]


def test_your_own_numbers_are_the_reason():
    picks = recommend(_all("anthropic", claude_sonnet_5_5={"lines": 2000, "flagged": 60, "files": 4}))
    sonnet = next(p for p in picks if p["model"] == "claude-sonnet-5-5")
    assert sonnet["seen"] == "used" and "3% of its lines needed a look, over 4 titles" in sonnet["why"]
    few = recommend(_all("anthropic", claude_sonnet_5_5={"lines": 100, "flagged": 50, "files": 1}))
    assert next(p for p in few if p["model"] == "claude-sonnet-5-5")["seen"] == "new"  # too little to go by


def test_many_lines_to_check_costs_the_label():
    picks = recommend(_all("anthropic", claude_opus_5_5={"lines": 2000, "flagged": 500, "files": 4}))
    assert _labels(picks)["quality"] == "claude-sonnet-5-5"
    best = next(p for p in picks if "quality" in p["labels"])
    assert "highest" not in best["why"]  # Opus scored higher, so that would not be true


def test_nothing_to_choose_from():
    assert recommend([]) == [] and recommend(_all("mistral")) == []
    assert recommend([Candidate(1, "Own", "llama"), Candidate(1, "Own", "qwen")]) == []  # no price, no score, no test
    picks = recommend([Candidate(1, "Own", "llama", wins=1, tests=1), Candidate(1, "Own", "qwen", tests=1)])
    assert _labels(picks) == {"quality": "llama"}


def test_one_model_at_two_services_counts_once():
    a, b = Candidate(1, "Claude", "claude-opus-5-5", 24), Candidate(2, "OpenRouter", "anthropic/claude-opus-5.5", 24)
    assert recommend([a, b]) == []


def test_each_test_takes_another_talkative_part():
    lines = [TranslationLine(position=i, source="one two three" if 10 <= i < 20 else "one two" if i >= 20 else "one", status="ok") for i in range(1, 30)]
    assert [passage(lines, 10, t) for t in range(3)] == [11, 1, 11]  # two whole parts fit; then from the start again
    assert passage(lines, 100, 5) == 1 and passage([], 10, 0) == 0


# ---------------------------------------------------------------- the blind test
async def _ready(services, world):
    await _library(services, world, movies="A", episodes=0)
    await services.bulk.start(Scope(all_missing=True), "scene")
    services.translator.start()
    await _settle(services)
    async with services.sessionmaker() as s:
        s.add(Service(provider="openai_compat", name="Second", model="mock-2", base_url="http://llm.test/v1",
                      api_key_enc=encrypt_secret("llm-key-654321"), position=1, rpm_limit=0, cost_per_1m_in=3.0, cost_per_1m_out=6.0))
        await s.commit()
        req = (await s.execute(select(TranslationRequest))).scalars().one()
        first, second = (await s.execute(select(Service).order_by(Service.position))).scalars()
    return req, [{"service_id": first.id, "model": first.model}, {"service_id": second.id, "model": second.model}]


async def test_names_stay_hidden_until_the_choice(services, world, client):
    req, models = await _ready(services, world)
    before = (services.media / "movies" / "A" / "A.he.srt").read_bytes()
    r = await client.post("/api/models/blind", json={"request_id": req.id, "models": models})
    assert r.status_code == 200, r.text
    test = r.json()
    assert "mock" not in r.text.lower() and "Second" not in r.text and "flagged" not in r.text
    assert test["letters"] == ["A", "B"] and all(set(ln["texts"]) == {"A", "B"} and all(ln["texts"].values()) for ln in test["lines"])
    assert (services.media / "movies" / "A" / "A.he.srt").read_bytes() == before
    async with services.sessionmaker() as s:
        row = (await s.execute(select(BlindTest))).scalars().one()
        order = [m["model"] for m in json.loads(row.models_json)]
        assert row.winner is None and test["cost_usd"] > 0
        assert sum(d.cost_usd for d in (await s.execute(select(StatDaily))).scalars()) >= test["cost_usd"]
    assert (await client.get("/api/models/advice")).json()["tests"] == []  # not decided yet

    assert (await client.post(f"/api/models/blind/{test['id']}/choose", json={"choice": "C"})).status_code == 400
    told = (await client.post(f"/api/models/blind/{test['id']}/choose", json={"choice": "B"})).json()
    assert [m["model"] for m in told["models"]] == order and [m["winner"] for m in told["models"]] == [False, True]
    again = (await client.post(f"/api/models/blind/{test['id']}/choose", json={"choice": "A"})).json()
    assert again == told  # the names are known by now, so the first answer stays

    advice = (await client.get("/api/models/advice")).json()
    best = next(p for p in advice["picks"] if "quality" in p["labels"])
    assert best["model"] == order[1] and best["seen"] == "tested" and best["cost_usd"] > 0
    assert all(m["test_usd"] < m["cost_usd"] for m in advice["models"])
    assert (await client.delete("/api/models/blind")).json() == {"ok": True}
    assert (await client.get("/api/models/advice")).json()["tests"] == []


async def test_about_the_same_goes_to_the_cheaper_one(services, world, client):
    req, models = await _ready(services, world)
    test = (await client.post("/api/models/blind", json={"request_id": req.id, "models": models})).json()
    told = (await client.post(f"/api/models/blind/{test['id']}/choose", json={"choice": "same"})).json()
    assert told["same"] and next(m["model"] for m in told["models"] if m["winner"]) == models[0]["model"]


async def test_blind_test_limits(services, world, client):
    req, models = await _ready(services, world)
    post = lambda **kw: client.post("/api/models/blind", json={"request_id": req.id, "models": models} | kw)  # noqa: E731
    assert (await post(models=[models[0], models[0]])).status_code == 400
    assert (await post(models=[models[0], {"service_id": 99, "model": "x"}])).status_code == 400
    assert (await post(request_id=999)).status_code == 404
    world.llm_mode = "down"
    r = await post()
    assert r.status_code == 400 and "Fewer than two models answered" in r.json()["detail"]
    world.llm_mode = "good"
    calls = len(world.llm_calls)
    await services.store.update({"compare_enabled": False})
    assert (await post()).status_code == 403
    await services.store.update({"compare_enabled": True})
    services.blind.comparer.allowed = lambda trigger: _no()
    assert (await post()).status_code == 403
    assert len(world.llm_calls) == calls  # nothing was sent, so nothing was paid
    async with services.sessionmaker() as s:
        assert not list((await s.execute(select(BlindTest))).scalars())


async def _no():
    return False


async def test_use_makes_it_the_usual_model(services, world, client):
    _, models = await _ready(services, world)
    async with services.sessionmaker() as s:
        s.add(Service(provider="anthropic", name="Claude", model="claude-haiku-5-5", api_key_enc=encrypt_secret("sk-ant-test-1"),
                      position=2, cost_per_1m_in=0.1, cost_per_1m_out=0.5))
        await s.commit()
    claude = (await client.get("/api/services")).json()[-1]
    assert (await client.post("/api/models/use", json={"service_id": claude["id"], "model": "claude-sonnet-5-5"})).status_code == 200
    first, *rest = (await client.get("/api/services")).json()
    assert (first["name"], first["model"], first["cost_per_1m_in"], first["has_api_key"]) == ("Claude", "claude-sonnet-5-5", 2, True)
    assert [s["name"] for s in rest] == ["Mock LLM", "Second"]
    assert (await client.post("/api/models/use", json={"service_id": 99, "model": "x"})).status_code == 404


async def test_titles_show_the_picks_and_the_model_of_the_show(services, world, client):
    await _library(services, world, movies="A", episodes=2)
    async with services.sessionmaker() as s:
        s.add(Service(provider="anthropic", name="Claude", model="claude-haiku-5-5", api_key_enc=encrypt_secret("sk-ant-test-1"), position=5))
        s.add(StatTally(date="2026-01-01", model="claude-haiku-5-5", trigger="manual", files=3, lines=1500, flagged=0))
        await s.commit()
        from app.models import Episode
        one, two = (await s.execute(select(Episode.id).order_by(Episode.id))).scalars()
        s.add(TranslationRequest(media_type="episode", episode_id=one, title="E1", source_path="a", output_path="b", target_lang="he",
                                 status="completed", model="claude-sonnet-5-5"))
        await s.commit()
    rows = {m["model"]: m for m in (await client.get(f"/api/episodes/{two}/models")).json()}
    assert rows["claude-opus-5-5"]["labels"] == ["quality"] and rows["claude-sonnet-5-5"]["same_show"] == 1
    assert "none of its lines needed a look, over 3 titles" in rows["claude-haiku-5-5"]["why"]
    assert not any("same_show" in m for m in (await client.get(f"/api/episodes/{one}/models")).json())  # itself doesn't count
    await services.store.update({"recommend_enabled": False})
    assert not any("labels" in m or "same_show" in m for m in (await client.get(f"/api/episodes/{two}/models")).json())
    assert (await client.get("/api/models/advice")).json()["picks"] == []
