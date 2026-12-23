"""What the page can offer for a title that failed, starting from another subtitle, and picking the model for one title."""
import httpx
import pytest
from sqlalchemy import select

from app.config import encrypt_secret
from app.models import Service, TranslationRequest
from app.services import files, sync
from app.services.translator import chosen_first, failure
from app.services.router import ProviderConfig

from .conftest import SRT_EN, he_line, make_video
from .test_sync import OFF, _queued

CUT = sync.Timing("cut")
SRT_HE = "".join(f"{i}\n00:00:{i * 4:02d},000 --> 00:00:{i * 4 + 2:02d},900\n{he_line(i)}\n\n" for i in range(1, 8))


async def _problem(client, rid):
    return (await client.get(f"/api/requests/{rid}")).json()["problem"]


@pytest.mark.parametrize("found,kind", [(OFF, "off"), (CUT, "cut")])
async def test_says_what_is_wrong_with_the_timing(services, world, sessionmaker_, monkeypatch, client, found, kind):
    _, rid, _ = await _queued(services, world, sessionmaker_, monkeypatch, found)
    assert await _problem(client, rid) is None
    await services.translator.run(rid)
    assert await _problem(client, rid) == kind
    await client.post(f"/api/requests/{rid}/resume")
    assert (await services.translator.run(rid)).status == "completed" and await _problem(client, rid) is None


async def test_no_service(services, world, sessionmaker_, monkeypatch, client):
    _, rid, _ = await _queued(services, world, sessionmaker_, monkeypatch, sync.Timing("ok"))
    async with sessionmaker_() as s:
        svc = (await s.execute(select(Service))).scalars().first()
        svc.enabled = False
        await s.commit()
    await services.translator.run(rid)
    assert await _problem(client, rid) == "no_service"
    async with sessionmaker_() as s:
        (await s.get(Service, svc.id)).enabled = True
        await s.commit()
    await client.post(f"/api/requests/{rid}/resume")
    assert (await services.translator.run(rid)).status == "completed"


def test_stopped_halfway():
    r = TranslationRequest(status="failed", done_lines=5, total_lines=9)
    assert failure(r) == "halfway"
    r.done_lines = 0
    assert failure(r) == "other"
    r.status = "completed"
    assert failure(r) is None


async def test_start_from_another_subtitle(services, world, sessionmaker_, monkeypatch, client):
    video, rid, _ = await _queued(services, world, sessionmaker_, monkeypatch, CUT, sync.Timing("ok"))
    assert (await client.get(f"/api/requests/{rid}/sources")).status_code == 409  # it hasn't failed
    await services.translator.run(rid)
    assert (await client.get(f"/api/requests/{rid}/sources")).json() == []
    he, other = video.with_name("Alpha.he.srt"), video.with_name("Alpha.fr.srt")
    async with sessionmaker_() as s:  # a translation TransArr made earlier is there already
        he.write_text("1\n00:00:01,000 --> 00:00:02,000\nישן\n", "utf-8")
        await files.remember(s, await s.get(TranslationRequest, rid))
        await s.commit()
    other.write_text(SRT_EN, "utf-8")  # turned up since: found without a sync
    (choice,) = (await client.get(f"/api/requests/{rid}/sources")).json()
    assert choice["path"] == str(other) and choice["lang"] == "fr"
    assert (await client.post(f"/api/requests/{rid}/source", json={"path": "/etc/passwd"})).status_code == 404
    new = (await client.post(f"/api/requests/{rid}/source", json={"path": str(other)})).json()["id"]
    assert new != rid and (await client.get(f"/api/requests/{rid}")).status_code == 404
    r = await services.translator.run(new)
    assert r.status in ("completed", "needs_review") and r.source_path == str(other)
    assert "ישן" not in he.read_text("utf-8")
    (kept,) = (await client.get("/api/kept")).json()["files"]  # and can be put back
    await client.post(f"/api/kept/{kept['id']}/put-back")
    assert "ישן" in he.read_text("utf-8")


async def test_an_automatic_title_does_not_replace_what_turned_up(services, world, sessionmaker_, monkeypatch, client):
    video, rid, _ = await _queued(services, world, sessionmaker_, monkeypatch, CUT)
    await services.translator.run(rid)
    async with sessionmaker_() as s:
        (await s.get(TranslationRequest, rid)).trigger = "automation"
        await s.commit()
    he, other = video.with_name("Alpha.he.srt"), video.with_name("Alpha.fr.srt")
    he.write_text(SRT_HE, "utf-8")
    other.write_text(SRT_EN, "utf-8")
    await client.get(f"/api/requests/{rid}/sources")
    r = await client.post(f"/api/requests/{rid}/source", json={"path": str(other)})
    assert r.status_code == 409 and "already" in r.json()["detail"]
    assert he.read_text("utf-8") == SRT_HE and (await client.get(f"/api/requests/{rid}")).status_code == 200


# ---------------------------------------------------------------- the model for one title
def test_the_picked_service_goes_first():
    a = ProviderConfig(1, "A", "anthropic", "claude-haiku-5-5", position=0, cost_per_1m_in=0.1, cost_per_1m_out=0.5)
    b = ProviderConfig(2, "B", "openai", "gpt-6-luna", position=1, cost_per_1m_in=7, cost_per_1m_out=9)
    assert chosen_first([a, b], None) == [a, b]
    assert chosen_first([a, b], '{"pick": {"service": 9, "model": "x"}}') == [a, b]  # removed since
    got = chosen_first([a, b], '{"pick": {"service": 2, "model": null}}')
    assert [c.name for c in sorted(got, key=lambda c: c.position)] == ["B", "A"] and got[0].cost_per_1m_in == 7
    got = chosen_first([a, b], '{"pick": {"service": 1, "model": "claude-opus-5-5"}}')
    assert (got[0].model_name, got[0].cost_per_1m_in, got[0].cost_per_1m_out) == ("claude-opus-5-5", 4, 20)
    assert a.model_name == "claude-haiku-5-5"  # the settings are not touched


async def test_translate_one_title_with_another_model(services, world, sessionmaker_, monkeypatch, client):
    async with sessionmaker_() as s:
        first = (await s.execute(select(Service))).scalars().first()
        s.add(Service(provider="anthropic", name="Claude", position=5, enabled=True, model="claude-haiku-5-5",
                      api_key_enc=encrypt_secret("sk-ant-test-123456")))
        await s.commit()
        second = (await s.execute(select(Service).where(Service.name == "Claude"))).scalar_one()
    folder = services.media / "movies" / "A"
    make_video(folder, "A", {"en": SRT_EN})
    world.add_movie(1, "A", "/movies/A/A.mkv")
    await services.library.sync_movies()
    models = (await client.get("/api/movies/1/models", params={"source_path": str(folder / "A.en.srt")})).json()
    assert [m["model"] for m in models if m["usual"]] == [first.model]
    claude = {m["model"]: m["cost_usd"] for m in models if m["service_id"] == second.id}
    assert claude["claude-opus-5-5"] > claude["claude-haiku-5-5"] > 0
    assert (await client.get("/api/episodes/99/models")).status_code == 404

    used = []
    make = services.translator.router_factory

    def factory(configs, *a, **kw):
        used.append([(c.name, c.model_name) for c in sorted(configs, key=lambda c: c.position)])
        return make([c for c in configs if c.id == first.id], *a, **kw)

    monkeypatch.setattr(services.translator, "router_factory", factory)
    await client.post("/api/movies/1/translate", json={"target_lang": "he", "service_id": second.id, "model": "claude-opus-5-5"})
    async with sessionmaker_() as s:
        rid = (await s.execute(select(TranslationRequest.id))).scalar_one()
    assert (await services.translator.run(rid)).status == "completed"
    assert used[0] == [("Claude", "claude-opus-5-5"), (first.name, first.model)]
    async with sessionmaker_() as s:
        assert (await s.get(Service, second.id)).model == "claude-haiku-5-5"
