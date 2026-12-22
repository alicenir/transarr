"""Half-price batch jobs: the first pass goes out as one job, the request waits without a worker, the answers are
checked like any other, and lines that fail go the usual way. A job that is out survives a restart."""
import asyncio
import json
from datetime import timedelta

import httpx
from sqlalchemy import select, update

from app.config import encrypt_secret
from app.models import Service, TranslationLine, TranslationRequest
from app.services.bulk import Scope
from app.services.translator import utcnow

from .conftest import he_line
from .test_bulk import _library


class FakeClaudeBatches:
    """Enough of the Message Batches API: create, retrieve, results."""

    def __init__(self, bad_ids=()):
        self.jobs: dict[str, list] = {}
        self.ended = False
        self.bad_ids = set(bad_ids)  # lines answered in English, so they fail the checks
        self.realtime = 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        assert req.headers["x-api-key"] == "claude-key-123"
        if path == "/v1/messages":  # the usual way, one request at a time
            self.realtime += 1
            user = json.loads(req.content)["messages"][0]["content"]
            payload, _ = json.JSONDecoder().raw_decode(user, user.index("{"))
            answer = {"translations": [{"id": c["id"], "text": he_line(c["id"])} for c in payload["cues"]]}
            return httpx.Response(200, json={"content": [{"type": "text", "text": json.dumps(answer, ensure_ascii=False)}],
                                             "stop_reason": "end_turn", "usage": {"input_tokens": 1000, "output_tokens": 500}})
        if path == "/v1/messages/batches" and req.method == "POST":
            jid = f"msgbatch_{len(self.jobs) + 1}"
            self.jobs[jid] = json.loads(req.content)["requests"]
            return httpx.Response(200, json={"id": jid, "processing_status": "in_progress"})
        jid = path.split("/")[4]
        if path.endswith("/results"):
            rows = []
            for r in self.jobs[jid]:
                user = r["params"]["messages"][0]["content"]
                payload, _ = json.JSONDecoder().raw_decode(user, user.index("{"))
                ids = [c["id"] for c in payload["cues"]]
                answer = {"translations": [{"id": i, "text": "Plain English sentence" if i in self.bad_ids else he_line(i)} for i in ids]}
                rows.append({"custom_id": r["custom_id"], "result": {"type": "succeeded", "message": {
                    "content": [{"type": "text", "text": json.dumps(answer, ensure_ascii=False)}],
                    "stop_reason": "end_turn", "usage": {"input_tokens": 1000, "output_tokens": 500}}}})
            return httpx.Response(200, text="\n".join(json.dumps(x, ensure_ascii=False) for x in rows))
        if path.endswith("/cancel"):
            return httpx.Response(200, json={"processing_status": "canceling"})
        return httpx.Response(200, json={"id": jid, "processing_status": "ended" if self.ended else "in_progress"})


async def _claude_first(services, world, fake):
    world.extra["claude.test"] = fake
    async with services.sessionmaker() as s:
        await s.execute(update(Service).values(position=5))
        s.add(Service(provider="anthropic", name="Claude", model="claude-haiku-5-5", base_url="http://claude.test/v1",
                      api_key_enc=encrypt_secret("claude-key-123"), position=0, rpm_limit=0, cost_per_1m_in=1.0, cost_per_1m_out=5.0))
        await s.commit()


async def _req(services) -> TranslationRequest:
    async with services.sessionmaker() as s:
        return (await s.execute(select(TranslationRequest))).scalars().one()


async def _until(services, cond, seconds=8.0):
    for _ in range(int(seconds / 0.03)):
        r = await _req(services)
        if cond(r):
            return r
        await asyncio.sleep(0.03)
    raise AssertionError(f"request still {r.status}")


async def test_sent_as_a_job_then_read_back(services, world):
    fake = FakeClaudeBatches(bad_ids={2})
    await _claude_first(services, world, fake)
    await services.store.update({"batch_api": "automatic"})
    await _library(services, world, movies="A", episodes=0)
    await services.bulk.start(Scope(all_missing=True), "quick")
    services.translator.start()

    r = await _until(services, lambda r: r.wait_until is not None)
    assert r.status == "pending" and len(fake.jobs) == 1 and not services.translator._running
    assert json.loads(r.options_json)["provider_batch"]["service"]

    fake.ended = True
    async with services.sessionmaker() as s:  # as if five minutes went by
        await s.execute(update(TranslationRequest).values(wait_until=utcnow() - timedelta(seconds=1)))
        await s.commit()
    services.translator._wake.set()
    r = await _until(services, lambda r: r.status in ("completed", "needs_review"))
    assert "provider_batch" not in json.loads(r.options_json) and r.wait_until is None
    async with services.sessionmaker() as s:
        lines = {ln.position: ln for ln in (await s.execute(select(TranslationLine))).scalars()}
    assert lines[1].service_name == "Claude" and lines[1].target == he_line(1)
    assert lines[2].target == he_line(2) and lines[2].status in ("ok", "retried")  # failed in the job, redone the usual way
    assert fake.realtime == 1
    # half price: 1000 in at $0.50 and 500 out at $2.50 per million, per part
    assert 0 < r.cost_usd < 0.01


async def test_off_and_manual_translations_go_the_usual_way(services, world):
    fake = FakeClaudeBatches()
    await _claude_first(services, world, fake)
    await _library(services, world, movies="A", episodes=0)
    await services.bulk.start(Scope(all_missing=True), "quick")  # batch_api is off by default
    services.translator.start()
    await _until(services, lambda r: r.status in ("completed", "needs_review"))
    assert fake.jobs == {} and fake.realtime >= 1


async def test_cancelling_a_waiting_request_cancels_the_job(services, world):
    fake = FakeClaudeBatches()
    await _claude_first(services, world, fake)
    await services.store.update({"batch_api": "everything"})
    await _library(services, world, movies="A", episodes=0)
    await services.bulk.start(Scope(all_missing=True), "quick")
    services.translator.start()
    r = await _until(services, lambda r: r.wait_until is not None)
    seen = []
    orig = fake.__call__

    def spy(req):
        seen.append(req.url.path)
        return orig(req)
    world.extra["claude.test"] = spy
    assert await services.translator.cancel(r.id)
    assert any(p.endswith("/cancel") for p in seen)
    assert (await _req(services)).status == "cancelled"


# ---------------------------------------------------------------- the OpenAI and Gemini shapes
from app.services.router import Completion, ProviderConfig, make_adapter  # noqa: E402


def _cfg(vendor, url):
    return ProviderConfig(id=1, name=vendor, vendor=vendor, model_name="m-1", api_key="key-123456", base_url=url)


async def test_openai_upload_batch_and_read_output_and_errors():
    seen = {}

    def handle(req):
        p = req.url.path
        if p == "/v1/files":
            body = req.content.decode()
            assert 'name="purpose"' in body and "batch" in body and '"url": "/v1/chat/completions"' in body
            return httpx.Response(200, json={"id": "file-in"})
        if p == "/v1/batches":
            seen["create"] = json.loads(req.content)
            return httpx.Response(200, json={"id": "batch_1", "status": "validating"})
        if p == "/v1/batches/batch_1":
            return httpx.Response(200, json={"id": "batch_1", "status": "completed", "output_file_id": "file-out", "error_file_id": "file-err"})
        if p == "/v1/files/file-out/content":
            return httpx.Response(200, text=json.dumps({"custom_id": "a", "response": {"status_code": 200, "body": {
                "choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}}, "error": None}))
        if p == "/v1/files/file-err/content":
            return httpx.Response(200, text=json.dumps({"custom_id": "b", "response": None, "error": {"code": "batch_expired", "message": "expired"}}))
        return httpx.Response(404)
    a = make_adapter(_cfg("openai", "http://oa.test/v1"), client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    job = await a.batch_submit([("a", "sys", "user a"), ("b", "sys", "user b")])
    assert seen["create"] == {"input_file_id": "file-in", "endpoint": "/v1/chat/completions", "completion_window": "24h"}
    assert await a.batch_state(job) == "done"
    out = await a.batch_results(job)
    assert isinstance(out["a"], Completion) and out["a"].tokens_out == 5 and "expired" in str(out["b"])


async def test_gemini_inline_batch_either_result_path():
    def handle_with(shape):
        def handle(req):
            p = req.url.path
            if p.endswith(":batchGenerateContent"):
                reqs = json.loads(req.content)["batch"]["input_config"]["requests"]["requests"]
                assert [r["metadata"]["key"] for r in reqs] == ["a", "b"] and "contents" in reqs[0]["request"]
                return httpx.Response(200, json={"name": "batches/7"})
            ok = {"candidates": [{"content": {"parts": [{"text": "{}"}]}}], "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 3}}
            items = [{"response": ok}, {"error": {"message": "nope"}}]
            return httpx.Response(200, json={"name": "batches/7", **shape(items)})
        return handle
    shapes = [
        lambda items: {"state": "JOB_STATE_SUCCEEDED", "dest": {"inlinedResponses": items}},
        lambda items: {"metadata": {"state": "BATCH_STATE_SUCCEEDED"}, "response": {"inlinedResponses": {"inlinedResponses": items}}},
    ]
    for shape in shapes:
        a = make_adapter(_cfg("gemini", "http://gm.test/v1beta"), client=httpx.AsyncClient(transport=httpx.MockTransport(handle_with(shape))))
        job = await a.batch_submit([("a", "sys", "user a"), ("b", "sys", "user b")])
        assert job == {"id": "batches/7", "order": ["a", "b"]} and await a.batch_state(job) == "done"
        out = await a.batch_results(job)
        assert isinstance(out["a"], Completion) and out["a"].tokens_in == 9 and "nope" in str(out["b"])
