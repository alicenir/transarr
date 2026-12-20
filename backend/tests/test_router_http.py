"""Mocked-HTTP tests: adapters, JSON repair, surgical retries, fallback, worker + cache, watcher."""
import json
import os
import shutil
import time
from pathlib import Path

import httpx
import pytest

from app.services import router as R
from app.services.glossary import GlossaryContext, compute_hash


# ============================================================================ helpers
def user_payload(request: httpx.Request) -> dict:
    body = json.loads(request.content)
    if "messages" in body:  # openai / anthropic
        user = body["messages"][-1]["content"]
    else:  # gemini
        user = body["contents"][0]["parts"][0]["text"]
    return json.loads(user[user.index('{"task"') :])


def he(i: int) -> str:
    return f"זהו תרגום עברי של המשפט מספר {i}"


def openai_reply(obj, tin=100, tout=50, raw: str | None = None) -> httpx.Response:
    content = raw if raw is not None else json.dumps(obj, ensure_ascii=False)
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": content}}], "usage": {"prompt_tokens": tin, "completion_tokens": tout}},
    )


def cfg(id=1, vendor="openai", role="primary", **kw) -> R.ProviderConfig:  # noqa: A002
    return R.ProviderConfig(id=id, name=f"p{id}", vendor=vendor, model_name="m", api_key="sk-test-secret-123456", role=role, **kw)


def adapter(handler, **kw) -> R.BaseProviderAdapter:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return R.make_adapter(cfg(**kw), client=client, backoff_base=0)


def cues(n: int, start: int = 1) -> list[R.BatchCue]:
    return [R.BatchCue(i, f"This is English sentence number {i}.", 2000) for i in range(start, start + n)]


# ============================================================================ JSON repair
@pytest.mark.parametrize(
    "raw",
    [
        '```json\n{"translations":[{"id":1,"text":"שלום"}]}\n```',
        'Sure! Here you go:\n{"translations":[{"id":1,"text":"שלום"},]}\nHope it helps.',
        '{"translations":[{"id":1,"text":"שלום"},],}',
        '[{"id": 1, "text": "שלום"}]',
        '{"translations":[{"id":"1","text":"שלום"}',  # truncated
        '{\u201ctranslations\u201d:[{\u201cid\u201d:1,\u201ctext\u201d:\u201cשלום\u201d}]}',
    ],
)
def test_repair_json_variants(raw):
    assert R.parse_translations(R.repair_json(raw)) == {1: "שלום"}


def test_repair_json_keeps_commas_and_braces_inside_strings():
    raw = '```\n{"translations":[{"id":1,"text":"כן, {לא} ]"}]}\n```'
    assert R.parse_translations(R.repair_json(raw)) == {1: "כן, {לא} ]"}


def test_repair_json_garbage_raises():
    with pytest.raises(R.JSONRepairError):
        R.repair_json("I cannot help with that.")


# ============================================================================ adapters
async def test_openai_backoff_on_429_and_5xx_then_success():
    calls = []

    def handler(req):
        calls.append(req)
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "0"})
        if len(calls) == 2:
            return httpx.Response(503)
        return openai_reply({"translations": [{"id": 1, "text": he(1)}]})

    a = adapter(handler)
    comp = await a.complete("sys", "user")
    assert len(calls) == 3
    assert comp.tokens_in == 100 and comp.tokens_out == 50
    assert calls[0].headers["authorization"] == "Bearer sk-test-secret-123456"
    assert json.loads(calls[0].content)["response_format"] == {"type": "json_object"}


async def test_4xx_not_retried_and_key_redacted():
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(401, text="invalid key sk-test-secret-123456")

    from app.config import register_secret

    register_secret("sk-test-secret-123456")
    with pytest.raises(R.ProviderError) as ei:
        await adapter(handler).complete("s", "u")
    assert len(calls) == 1
    assert "sk-test-secret-123456" not in str(ei.value)


async def test_exhausted_retries_raise():
    a = adapter(lambda req: httpx.Response(500))
    a.max_attempts = 3
    with pytest.raises(R.ProviderError):
        await a.complete("s", "u")


async def test_anthropic_shape():
    def handler(req):
        assert req.url.path == "/v1/messages"
        assert req.headers["x-api-key"] == "sk-test-secret-123456"
        assert req.headers["anthropic-version"] == "2023-06-01"
        body = json.loads(req.content)
        assert body["system"].startswith("You are")
        return httpx.Response(
            200,
            json={"content": [{"type": "text", "text": '{"translations":[{"id":1,"text":"שלום"}]}'}],
                  "usage": {"input_tokens": 7, "output_tokens": 3}},
        )

    comp = await adapter(handler, vendor="anthropic").complete("You are", "u")
    assert R.parse_translations(R.repair_json(comp.text)) == {1: "שלום"}
    assert (comp.tokens_in, comp.tokens_out) == (7, 3)


async def test_gemini_shape_key_in_header_not_url():
    def handler(req):
        assert "key=" not in str(req.url)
        assert req.headers["x-goog-api-key"] == "sk-test-secret-123456"
        assert req.url.path.endswith("/models/m:generateContent")
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": '{"translations":[{"id":1,"text":"שלום"}]}'}]}}],
                  "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 4}},
        )

    comp = await adapter(handler, vendor="gemini").complete("s", "u")
    assert comp.tokens_in == 11


async def test_openai_compat_no_response_format_and_fence_repair():
    def handler(req):
        assert req.url.host == "llm.local"
        assert "response_format" not in json.loads(req.content)
        return openai_reply(None, raw='```json\n{"translations":[{"id":1,"text":"שלום",}]}\n```')

    a = adapter(handler, vendor="openai_compat", base_url="http://llm.local/v1")
    router = R.ProviderRouter(a, primary_retries=0)
    out = await router.translate_cues([R.BatchCue(1, "Hello there friend")])
    assert out[1].status == "ok" and out[1].text == "שלום"


async def test_rate_limiter_blocks_over_rpm():
    now = [0.0]
    slept = []

    async def fake_sleep(s):
        slept.append(s)
        now[0] += s

    lim = R.RateLimiter(2, clock=lambda: now[0], sleep=fake_sleep)
    await lim.acquire()
    await lim.acquire()
    await lim.acquire()  # must wait ~60s
    assert slept and slept[0] == pytest.approx(60.01)


# ============================================================================ surgical retry
async def test_partial_retry_only_resends_failed_ids():
    requests = []

    def handler(req):
        p = user_payload(req)
        ids = [c["id"] for c in p["cues"]]
        requests.append((ids, [c["id"] for c in p["context_before"]], [c["id"] for c in p["context_after"]]))
        if len(requests) == 1:
            # id 2 missing, id 3 left in English, id 4 fine
            return openai_reply({"translations": [{"id": 1, "text": he(1)}, {"id": 3, "text": "This is English"},
                                                  {"id": 4, "text": he(4)}, {"id": 5, "text": he(5)}]})
        return openai_reply({"translations": [{"id": i, "text": he(i)} for i in ids]})

    router = R.ProviderRouter(adapter(handler), primary_retries=2)
    batch = cues(5)
    out = await router.translate_cues(batch, all_ids=[c.id for c in batch])
    assert requests[0][0] == [1, 2, 3, 4, 5]
    assert requests[1][0] == [2, 3]  # only the failed ids
    assert 1 in requests[1][1] and 4 in requests[1][2]  # neighbours supplied as read-only context
    assert len(requests) == 2
    assert {i: o.status for i, o in out.items()} == {1: "ok", 2: "retried", 3: "retried", 4: "ok", 5: "ok"}
    assert out[2].retry_count == 1


async def test_fallback_used_after_primary_retries_then_flag():
    prim_calls, fb_calls = [], []

    def primary(req):
        ids = [c["id"] for c in user_payload(req)["cues"]]
        prim_calls.append(ids)
        # id 2 is always returned untranslated by the primary
        return openai_reply({"translations": [{"id": i, "text": he(i) if i != 2 else "Still English text"} for i in ids]})

    def fallback(req):
        ids = [c["id"] for c in user_payload(req)["cues"]]
        fb_calls.append(ids)
        return openai_reply({"translations": [{"id": i, "text": he(i)} for i in ids]})

    router = R.ProviderRouter(adapter(primary), adapter(fallback, id=2, role="fallback"), primary_retries=2, fallback_retries=1)
    out = await router.translate_cues(cues(3))
    assert prim_calls == [[1, 2, 3], [2], [2]]
    assert fb_calls == [[2]]
    assert out[2].status == "retried" and out[2].retry_count == 3 and out[2].provider_id == 2


async def test_flagged_when_everything_fails_keeps_last_text():
    def bad(req):
        ids = [c["id"] for c in user_payload(req)["cues"]]
        return openai_reply({"translations": [{"id": i, "text": "no hebrew here at all"} for i in ids]})

    router = R.ProviderRouter(adapter(bad), adapter(bad, id=2, role="fallback"), primary_retries=2, fallback_retries=1)
    out = await router.translate_cues(cues(2))
    assert all(o.status == "flagged" for o in out.values())
    assert out[1].flag_reason == "no_hebrew"
    assert out[1].text == "no hebrew here at all"
    assert out[1].retry_count == 3


async def test_bad_json_then_recovery():
    n = [0]

    def handler(req):
        n[0] += 1
        ids = [c["id"] for c in user_payload(req)["cues"]]
        if n[0] == 1:
            return openai_reply(None, raw="Sorry, I can't format that.")
        return openai_reply({"translations": [{"id": i, "text": he(i)} for i in ids]})

    out = await R.ProviderRouter(adapter(handler), primary_retries=1).translate_cues(cues(2))
    assert all(o.status == "retried" for o in out.values())


async def test_secondary_lang_marked_in_prompt_and_glossary_injected():
    seen = {}

    def handler(req):
        body = json.loads(req.content)
        seen["user"] = body["messages"][-1]["content"]
        p = user_payload(req)
        seen["cues"] = p["cues"]
        return openai_reply({"translations": [{"id": c["id"], "text": he(c["id"])} for c in p["cues"]]})

    terms = [{"source_term": "Springfield", "hebrew_term": "ספרינגפילד", "gender": "f", "case_sensitive": False, "notes": None},
             {"source_term": "Unused", "hebrew_term": "לא", "gender": None, "case_sensitive": False, "notes": None}]
    g = GlossaryContext(1, "Show", "Casual teen slang", terms, compute_hash("Casual teen slang", terms))
    batch = [R.BatchCue(1, "Welcome to Springfield, everyone!"),
             R.BatchCue(2, "¿Dónde está mi hermano ahora mismo?", lang="es", is_secondary=True)]
    await R.ProviderRouter(adapter(handler)).translate_cues(batch, glossary=g)
    assert seen["cues"][1]["lang"] == "es" and "lang" not in seen["cues"][0]
    assert "Springfield → ספרינגפילד" in seen["user"]
    assert "Unused" not in seen["user"]  # only relevant terms
    assert "Casual teen slang" in seen["user"]


async def test_polish_pass_only_accepts_valid_output():
    def primary(req):
        ids = [c["id"] for c in user_payload(req)["cues"]]
        return openai_reply({"translations": [{"id": i, "text": he(i)} for i in ids]})

    def polish(req):
        return openai_reply({"translations": [{"id": 1, "text": "ליטוש מעולה"}, {"id": 2, "text": "English leak"}]})

    r = R.ProviderRouter(adapter(primary), polish=adapter(polish, id=3, role="polish"), enable_polish=True)
    out = await r.translate_cues(cues(2))
    assert out[1].text == "ליטוש מעולה"
    assert out[2].text == he(2)


def test_glossary_hash_stable_and_order_independent():
    a = [{"source_term": "A", "hebrew_term": "א"}, {"source_term": "B", "hebrew_term": "ב"}]
    assert compute_hash(None, a) == compute_hash(None, list(reversed(a)))
    assert compute_hash(None, []) == "none"
    assert compute_hash("tone", a) != compute_hash(None, a)


# ============================================================================ worker end-to-end
@pytest.fixture
def translator_transport():
    state = {"calls": 0, "cue_ids": []}

    def handler(req):
        state["calls"] += 1
        p = user_payload(req)
        state["cue_ids"].extend(c["id"] for c in p["cues"])
        return openai_reply({"translations": [{"id": c["id"], "text": he(c["id"])} for c in p["cues"]]})

    return state, httpx.MockTransport(handler)


async def _seed_provider(session):
    from app.config import encrypt_secret
    from app.models import Provider

    session.add(Provider(name="mock", vendor="openai", model_name="gpt-test", api_key_enc=encrypt_secret("sk-abcdef123456"),
                         role="primary", cost_per_1m_in=1.0, cost_per_1m_out=2.0))
    await session.commit()


async def test_worker_end_to_end_with_cache(db_session, tmp_path, fixtures_dir, translator_transport):
    from sqlalchemy import func, select

    from app import db as dbmod
    from app.models import Cue, Job, TranslationCache
    from app.services import worker as W

    state, transport = translator_transport
    await _seed_provider(db_session)
    src = tmp_path / "Show.S01E01.en.srt"
    shutil.copy(fixtures_dir / "mixed.en.srt", src)

    registry = R.AdapterRegistry(client=httpx.AsyncClient(transport=transport), backoff_base=0)
    hooks_called = []

    async def hook(job):
        hooks_called.append(job.output_path)

    pipe = W.TranslationPipeline(dbmod.session_factory(), registry, [hook])
    job, created = await W.create_job(db_session, str(src), "rtl_marks")
    assert created and job.output_path.endswith("Show.S01E01.he.srt")
    dup, created2 = await W.create_job(db_session, str(src), "rtl_marks")
    assert not created2 and dup.id == job.id  # deduplicated while active

    done = await pipe.run_job(job.id)
    assert done.status == "completed", done.error_message
    assert done.detected_primary_lang == "en"
    assert set(json.loads(done.detected_secondary_langs_json)) >= {"es", "fr"}
    assert done.total_cues == 11 and done.flagged_cues == 0
    assert done.tokens_in > 0 and done.estimated_cost_usd > 0
    out = Path(done.output_path).read_text(encoding="utf-8")
    assert "\u200f" in out and "המשפט מספר" in out
    assert "♪" in out  # note-only cue passed through untouched
    assert 11 not in state["cue_ids"]  # passthrough cue never sent to the model
    assert hooks_called == [done.output_path]

    async with dbmod.session_factory()() as s:
        n_cache = (await s.execute(select(func.count()).select_from(TranslationCache))).scalar()
        assert n_cache == 10
        sec = (await s.execute(select(Cue).where(Cue.job_id == job.id, Cue.cue_index == 4))).scalar_one()
        assert sec.is_secondary_lang and sec.detected_lang == "es"

    # second run of the same content: 100% cache hits, no HTTP calls
    calls_before = state["calls"]
    src2 = tmp_path / "Copy.en.srt"
    shutil.copy(fixtures_dir / "mixed.en.srt", src2)
    job2, _ = await W.create_job(db_session, str(src2), "clean_utf8")
    done2 = await pipe.run_job(job2.id)
    assert done2.status == "completed"
    assert state["calls"] == calls_before
    async with dbmod.session_factory()() as s:
        hits = (await s.execute(select(func.count()).select_from(Cue).where(Cue.job_id == job2.id, Cue.cache_hit.is_(True)))).scalar()
        assert hits == 10
        j2 = await s.get(Job, job2.id)
        assert "\u200f" not in Path(j2.output_path).read_text(encoding="utf-8")


async def test_worker_fails_cleanly_without_provider(db_session, tmp_path, fixtures_dir):
    from app import db as dbmod
    from app.services import worker as W

    src = tmp_path / "a.en.srt"
    shutil.copy(fixtures_dir / "mixed.en.srt", src)
    pipe = W.TranslationPipeline(dbmod.session_factory(), R.AdapterRegistry())
    job, _ = await W.create_job(db_session, str(src))
    done = await pipe.run_job(job.id)
    assert done.status == "failed" and "primary provider" in done.error_message


async def test_worker_flags_and_retranslate(db_session, tmp_path, fixtures_dir):
    from sqlalchemy import select

    from app import db as dbmod
    from app.models import Cue
    from app.services import worker as W

    mode = {"bad": True}

    def handler(req):
        p = user_payload(req)
        return openai_reply({"translations": [
            {"id": c["id"], "text": ("Untranslated" if mode["bad"] and c["id"] == 8 else he(c["id"]))} for c in p["cues"]]})

    await _seed_provider(db_session)
    src = tmp_path / "b.en.srt"
    shutil.copy(fixtures_dir / "mixed.en.srt", src)
    registry = R.AdapterRegistry(client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), backoff_base=0)
    pipe = W.TranslationPipeline(dbmod.session_factory(), registry)
    job, _ = await W.create_job(db_session, str(src))
    done = await pipe.run_job(job.id)
    assert done.status == "needs_review" and done.flagged_cues == 1
    assert Path(done.output_path).exists()  # still written, flagged cue keeps best attempt

    mode["bad"] = False
    again = await pipe.retranslate_flagged(job.id)
    assert again.status == "completed" and again.flagged_cues == 0
    async with dbmod.session_factory()() as s:
        c8 = (await s.execute(select(Cue).where(Cue.job_id == job.id, Cue.cue_index == 8))).scalar_one()
        assert c8.status == "retried" and c8.translated_text == he(8)


async def test_queue_recovers_interrupted_jobs(db_session, tmp_path):
    from app import db as dbmod
    from app.models import Job
    from app.services import worker as W

    db_session.add(Job(file_path="/x.srt", output_path="/x.he.srt", status="translating"))
    await db_session.commit()
    q = W.JobQueue(W.TranslationPipeline(dbmod.session_factory(), R.AdapterRegistry()), concurrency=1)
    assert await q.recover() == 1
    assert q.depth == 1


# ============================================================================ watcher
async def test_watcher_waits_for_stable_file_and_skips_existing_hebrew(tmp_path, fixtures_dir):
    from app.services.watcher import FolderWatcher

    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "Movie.mkv").write_bytes(b"\0" * 10)
    shutil.copy(fixtures_dir / "mixed.en.srt", lib / "Movie.en.srt")
    (lib / "Done.mkv").write_bytes(b"\0" * 10)
    (lib / "Done.he.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nשלום עולם, מה שלומכם היום\n", encoding="utf-8")
    shutil.copy(fixtures_dir / "mixed.en.srt", lib / "Done.en.srt")
    (lib / "NoSubs.mkv").write_bytes(b"\0" * 10)

    queued = []

    async def enqueue(p):
        queued.append(p.name)
        return True

    w = FolderWatcher([lib], 60, enqueue)
    assert await w.run_once() == 0  # first sighting: not yet stable
    assert await w.run_once() == 1
    assert queued == ["Movie.mkv"]
    assert await w.run_once() == 0  # not re-queued
