"""Mocked-HTTP tests: adapters, JSON repair, surgical retries, service cascade, prompts."""
import json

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


def cfg(id=1, vendor="openai", **kw) -> R.ProviderConfig:  # noqa: A002
    return R.ProviderConfig(id=id, name=f"p{id}", vendor=vendor, model_name="m", api_key="sk-test-secret-123456", **kw)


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
        assert body["system"][0]["text"].startswith("You are")
        assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
        assert "temperature" not in body  # current Claude models answer 400 to it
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
    router = R.ProviderRouter([a], primary_retries=0)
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

    router = R.ProviderRouter([adapter(handler)], primary_retries=2)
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

    router = R.ProviderRouter([adapter(primary), adapter(fallback, id=2)], primary_retries=2, fallback_retries=1)
    out = await router.translate_cues(cues(3))
    assert prim_calls == [[1, 2, 3], [2], [2]]
    assert fb_calls == [[2]]
    assert out[2].status == "retried" and out[2].retry_count == 3 and out[2].service_name == "p2"


async def test_flagged_when_everything_fails_keeps_last_text():
    def bad(req):
        ids = [c["id"] for c in user_payload(req)["cues"]]
        return openai_reply({"translations": [{"id": i, "text": "no hebrew here at all"} for i in ids]})

    router = R.ProviderRouter([adapter(bad), adapter(bad, id=2)], primary_retries=2, fallback_retries=1)
    out = await router.translate_cues(cues(2))
    assert all(o.status == "flagged" for o in out.values())
    assert "wrong_script" in out[1].flag_reason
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

    out = await R.ProviderRouter([adapter(handler)], primary_retries=1).translate_cues(cues(2))
    assert all(o.status == "retried" for o in out.values())


async def test_secondary_lang_marked_in_prompt_and_glossary_injected():
    seen = {}

    def handler(req):
        body = json.loads(req.content)
        seen["user"] = body["messages"][-1]["content"]
        p = user_payload(req)
        seen["cues"] = p["cues"]
        return openai_reply({"translations": [{"id": c["id"], "text": he(c["id"])} for c in p["cues"]]})

    terms = [{"source_term": "Springfield", "target_term": "ספרינגפילד", "case_sensitive": False, "notes": "a town"},
             {"source_term": "Unused", "target_term": "לא", "case_sensitive": False, "notes": None}]
    g = GlossaryContext("he", terms, compute_hash(terms))
    batch = [R.BatchCue(1, "Welcome to Springfield, everyone!"),
             R.BatchCue(2, "¿Dónde está mi hermano ahora mismo?", lang="es", is_secondary=True)]
    await R.ProviderRouter([adapter(handler)]).translate_cues(batch, glossary=g)
    assert seen["cues"][1]["lang"] == "es" and "lang" not in seen["cues"][0]
    assert "Springfield → ספרינגפילד — a town" in seen["user"]
    assert "Unused" not in seen["user"]  # only relevant terms


async def test_polish_pass_only_accepts_valid_output():
    def handler(req):
        user = json.loads(req.content)["messages"][-1]["content"]
        if '"draft"' in user:  # proofread pass
            return openai_reply({"translations": [{"id": 1, "text": "ליטוש מעולה"}, {"id": 2, "text": "English leak"}]})
        ids = [c["id"] for c in user_payload(req)["cues"]]
        return openai_reply({"translations": [{"id": i, "text": he(i)} for i in ids]})

    r = R.ProviderRouter([adapter(handler)], enable_polish=True)
    out = await r.translate_cues(cues(2))
    assert out[1].text == "ליטוש מעולה"
    assert out[2].text == he(2)


def test_glossary_hash_stable_and_order_independent():
    a = [{"source_term": "A", "target_term": "א"}, {"source_term": "B", "target_term": "ב"}]
    assert compute_hash(a) == compute_hash(list(reversed(a)))
    assert compute_hash([]) == "none"
    assert compute_hash(a) != compute_hash(a[:1])


# ============================================================================ cascade + prompts
async def test_three_service_cascade_in_order():
    calls = []

    def make(name, good):
        def h(req):
            ids = [c["id"] for c in user_payload(req)["cues"]]
            calls.append(name)
            return openai_reply({"translations": [{"id": i, "text": he(i) if good else "nope english"} for i in ids]})
        return h

    r = R.ProviderRouter([adapter(make("a", False)), adapter(make("b", False), id=2), adapter(make("c", True), id=3)],
                         primary_retries=0, fallback_retries=1)
    out = await r.translate_cues(cues(1))
    assert calls == ["a", "b", "c"]
    assert out[1].service_name == "p3" and out[1].status == "retried"


async def test_spanish_target_prompt_and_validation():
    seen = {}

    def handler(req):
        body = json.loads(req.content)
        seen["system"] = body["messages"][0]["content"]
        p = user_payload(req)
        seen["target"] = p["target_language"]
        return openai_reply({"translations": [{"id": c["id"], "text": "Esta es la frase en español"} for c in p["cues"]]})

    r = R.ProviderRouter([adapter(handler)], target_lang="es", custom_instructions="Use Latin American Spanish.")
    out = await r.translate_cues(cues(1))
    assert out[1].status == "ok"
    assert seen["target"] == "es"
    assert "spoken Spanish" in seen["system"] and "Hebrew" not in seen["system"]
    assert "Use Latin American Spanish." in seen["system"]


def test_hebrew_prompt_has_hebrew_rules():
    assert "Israeli register" in R.system_prompt("he")
    assert "Israeli register" not in R.system_prompt("fr")


async def test_context_entries_carry_known_translations():
    seen = {}

    def handler(req):
        p = user_payload(req)
        seen.update(p)
        return openai_reply({"translations": [{"id": c["id"], "text": he(c["id"])} for c in p["cues"]]})

    lookup = {i: R.BatchCue(i, f"Sentence number {i} here.", 2000, translation=he(i) if i < 3 else None) for i in range(1, 6)}
    await R.ProviderRouter([adapter(handler)]).translate_cues([lookup[3]], context_lookup=lookup, all_ids=[1, 2, 3, 4, 5])
    assert seen["context_before"][-1] == {"id": 2, "text": "Sentence number 2 here.", "translation": he(2)}
    assert seen["context_after"][0] == {"id": 4, "text": "Sentence number 4 here."}


async def test_deepseek_uses_its_base_url():
    def handler(req):
        assert req.url.host == "api.deepseek.com"
        ids = [c["id"] for c in user_payload(req)["cues"]]
        return openai_reply({"translations": [{"id": i, "text": he(i)} for i in ids]})

    out = await R.ProviderRouter([adapter(handler, vendor="deepseek")]).translate_cues(cues(1))
    assert out[1].status == "ok"


async def test_a_retry_says_what_was_wrong():
    seen = []

    def handler(req):
        sent = user_payload(req)["cues"]
        seen.append({c["id"]: c.get("fix") for c in sent})
        return openai_reply({"translations": [{"id": c["id"], "text": he(c["id"]) if c["id"] != 2 or c.get("fix") else "אתה/את רציני/ת?"} for c in sent]})

    out = await R.ProviderRouter([adapter(handler)], primary_retries=1).translate_cues(cues(3))
    assert seen[0] == {1: None, 2: None, 3: None} and list(seen[1]) == [2] and "No slash" in seen[1][2]
    assert out[2].status == "retried" and "/" not in out[2].text
