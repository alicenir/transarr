"""Translation requests end-to-end (mock LLM), resume/retry/cancel, and automation rules."""
import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import Episode, Movie, TranslationLine, TranslationRequest
from app.services.rtl_formatter import RLM
from app.services.translator import RequestSpec, create_request
from pathlib import Path

from .conftest import HE_WORDS, SRT_EN, make_video


async def _sync_alpha(services, world, subs=None):
    video = make_video(services.media / "movies" / "Alpha", "Alpha", subs if subs is not None else {"en": SRT_EN})
    world.add_movie(1, "Alpha", "/movies/Alpha/Alpha.mkv")
    await services.library.sync_movies()
    return video


async def _movie(sessionmaker_):
    async with sessionmaker_() as s:
        return (await s.execute(select(Movie))).scalar_one()


async def _req(sessionmaker_, rid):
    async with sessionmaker_() as s:
        return await s.get(TranslationRequest, rid)


async def test_manual_translate_writes_rtl_srt_and_indexes_it(services, world, sessionmaker_):
    video = await _sync_alpha(services, world)
    m = await _movie(sessionmaker_)
    d = await services.automation.queue_movie(m.id, "manual", respect_rules=False)
    assert len(d.specs) == 1
    async with sessionmaker_() as s:
        req = (await s.execute(select(TranslationRequest))).scalar_one()
    done = await services.translator.run(req.id)
    assert done.status == "completed", done.error
    out = video.with_name("Alpha.he.srt")
    assert out.exists() and done.output_path == str(out)
    text = out.read_text(encoding="utf-8")
    assert RLM in text and HE_WORDS in text
    assert done.done_lines == done.total_lines == 7 and done.progress == 100
    assert done.cost_usd > 0
    # sidecar re-indexed, Hebrew now present → nothing more to do
    m = await _movie(sessionmaker_)
    assert any(x.lang == "he" and x.valid for x in m.subtitles)
    d2 = await services.automation.queue_movie(m.id, "automation")
    assert not d2.specs and d2.reason == "already translated"


async def test_cache_reused_for_identical_lines(services, world, sessionmaker_):
    await _sync_alpha(services, world)
    m = await _movie(sessionmaker_)
    await services.automation.queue_movie(m.id, "manual", respect_rules=False)
    async with sessionmaker_() as s:
        rid = (await s.execute(select(TranslationRequest.id))).scalar_one()
    await services.translator.run(rid)
    calls = len(world.llm_calls)
    async with sessionmaker_() as s:  # one that stopped halfway gets back every line that was paid for
        (await s.get(TranslationRequest, rid)).status = "failed"
        await s.commit()
    await services.translator.reset_for_retry(rid)
    r = await services.translator.run(rid)
    assert r.status == "completed" and len(world.llm_calls) == calls
    async with sessionmaker_() as s:
        lines = (await s.execute(select(TranslationLine).where(TranslationLine.request_id == rid))).scalars().all()
    assert all(ln.cache_hit and ln.service_name == "cache" for ln in lines)
    await services.translator.reset_for_retry(rid)  # start over on a finished one: a new translation
    r = await services.translator.run(rid)
    assert r.status == "completed" and len(world.llm_calls) > calls


async def test_untranslated_output_is_flagged_needs_review(services, world, sessionmaker_):
    await _sync_alpha(services, world)
    world.llm_mode = "english"
    m = await _movie(sessionmaker_)
    await services.automation.queue_movie(m.id, "manual", respect_rules=False)
    async with sessionmaker_() as s:
        rid = (await s.execute(select(TranslationRequest.id))).scalar_one()
    r = await services.translator.run(rid)
    # every line flagged → nothing usable → failed with a helpful message, no file written
    assert r.status == "failed" and "did not return a usable translation" in r.error
    assert not os.path.exists(r.output_path)
    world.llm_mode = "good"
    await services.translator.reset_for_retry(rid, only_flagged=True)
    r = await services.translator.run(rid)
    assert r.status == "completed" and r.flagged_lines == 0


async def test_service_down_fails_then_resume_continues(services, world, sessionmaker_):
    await _sync_alpha(services, world)
    world.llm_mode = "down"
    m = await _movie(sessionmaker_)
    await services.automation.queue_movie(m.id, "manual", respect_rules=False)
    async with sessionmaker_() as s:
        rid = (await s.execute(select(TranslationRequest.id))).scalar_one()
    r = await services.translator.run(rid)
    assert r.status == "failed" and "No AI service answered" in r.error
    assert "llm-key" not in (r.error or "")
    world.llm_mode = "good"
    r = await services.translator.run(rid)  # resume: service_error lines are retried
    assert r.status == "completed"


async def test_no_service_configured_fails_cleanly(services, world, sessionmaker_):
    from app.models import Service

    async with sessionmaker_() as s:
        for svc in (await s.execute(select(Service))).scalars():
            await s.delete(svc)
        await s.commit()
    await _sync_alpha(services, world)
    m = await _movie(sessionmaker_)
    await services.automation.queue_movie(m.id, "manual", respect_rules=False)
    async with sessionmaker_() as s:
        rid = (await s.execute(select(TranslationRequest.id))).scalar_one()
    r = await services.translator.run(rid)
    assert r.status == "failed" and "No AI service is set up" in r.error


async def test_source_already_in_target_is_refused(services, world, sessionmaker_, tmp_path):
    src = tmp_path / "media" / "movies" / "x.srt"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text("".join(f"{i}\n00:00:0{i},000 --> 00:00:0{i},500\nזאת שורה בעברית מספר {i}\n\n" for i in range(1, 6)),
                   encoding="utf-8")
    async with sessionmaker_() as s:
        req, _ = await create_request(s, services.store, RequestSpec(str(src), "he", "x"))
    r = await services.translator.run(req.id)
    assert r.status == "failed" and "already in Hebrew" in r.error


async def test_duplicate_active_request_is_deduplicated(services, world, sessionmaker_):
    await _sync_alpha(services, world)
    m = await _movie(sessionmaker_)
    await services.automation.queue_movie(m.id, "manual", respect_rules=False)
    d = await services.automation.queue_movie(m.id, "manual", respect_rules=False)
    async with sessionmaker_() as s:
        assert len((await s.execute(select(TranslationRequest))).scalars().all()) == 1
    assert d.specs  # decided to translate, but create_request returned the existing one


async def test_spanish_target_and_multiple_targets(services, world, sessionmaker_):
    await services.store.update({"target_languages": ["he", "es"]})
    await _sync_alpha(services, world)
    m = await _movie(sessionmaker_)
    d = await services.automation.queue_movie(m.id, "automation")
    assert sorted(s.target_lang for s in d.specs) == ["es", "he"]
    await services.store.update({"first_target_only": True})
    async with sessionmaker_() as s:
        for r in (await s.execute(select(TranslationRequest))).scalars():
            await s.delete(r)
        await s.commit()
    d = await services.automation.queue_movie(m.id, "automation")
    assert [s.target_lang for s in d.specs] == ["he"]


async def test_cancel_running_request(services, world, sessionmaker_):
    await _sync_alpha(services, world)
    m = await _movie(sessionmaker_)
    await services.automation.queue_movie(m.id, "manual", respect_rules=False)
    async with sessionmaker_() as s:
        rid = (await s.execute(select(TranslationRequest.id))).scalar_one()
    # cancel before a worker picks it up
    assert await services.translator.cancel(rid)
    r = await _req(sessionmaker_, rid)
    assert r.status == "cancelled"
    assert not await services.translator.cancel(rid)  # already finished


async def test_recover_resumes_interrupted(services, world, sessionmaker_):
    await _sync_alpha(services, world)
    m = await _movie(sessionmaker_)
    await services.automation.queue_movie(m.id, "manual", respect_rules=False)
    async with sessionmaker_() as s:
        r = (await s.execute(select(TranslationRequest))).scalar_one()
        r.status = "in_progress"  # as if the container died mid-run
        await s.commit()
    assert await services.translator.recover() == 1
    services.translator.start()
    for _ in range(100):
        r = await _req(sessionmaker_, r.id)
        if r.status not in ("pending", "in_progress"):
            break
        await asyncio.sleep(0.05)
    assert r.status == "completed"


async def _start_blocked(services, world, sessionmaker_, monkeypatch) -> int:
    """Start the workers with a translation that never finishes; returns the running request id."""
    await _sync_alpha(services, world)
    started = asyncio.Event()

    async def never(*_a, **_k):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(services.translator, "_translate", never)
    m = await _movie(sessionmaker_)
    await services.automation.queue_movie(m.id, "manual", respect_rules=False)
    services.translator.start()
    await asyncio.wait_for(started.wait(), 5)
    async with sessionmaker_() as s:
        return (await s.execute(select(TranslationRequest.id))).scalar_one()


async def test_shutdown_mid_request_returns_and_stays_resumable(services, world, sessionmaker_, monkeypatch):
    rid = await _start_blocked(services, world, sessionmaker_, monkeypatch)
    await asyncio.wait_for(services.translator.stop(), 5)  # used to hang forever
    assert (await _req(sessionmaker_, rid)).status == "in_progress"  # recover() picks it up on next start


async def test_cancel_mid_request_keeps_worker_alive(services, world, sessionmaker_, monkeypatch):
    rid = await _start_blocked(services, world, sessionmaker_, monkeypatch)
    assert await services.translator.cancel(rid)
    for _ in range(100):
        if (await _req(sessionmaker_, rid)).status == "cancelled":
            break
        await asyncio.sleep(0.02)
    assert (await _req(sessionmaker_, rid)).status == "cancelled"
    assert all(not w.done() for w in services.translator._workers)


# ============================================================================ automation rules
async def test_automation_rules(services, world, sessionmaker_):
    md = services.media / "movies"
    make_video(md / "A", "A", {"en": SRT_EN})
    make_video(md / "B", "B", {"en": SRT_EN})
    make_video(md / "C", "C", {"en": SRT_EN})
    make_video(md / "D", "D", {"fr": SRT_EN})  # no source in the configured source languages
    make_video(md / "E", "E", {"en": SRT_EN})
    recent = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    world.add_movie(1, "A", "/movies/A/A.mkv")
    world.add_movie(2, "B", "/movies/B/B.mkv", monitored=False)
    world.add_movie(3, "C", "/movies/C/C.mkv", added=recent)
    world.add_movie(4, "D", "/movies/D/D.mkv")
    world.add_movie(5, "E", "/movies/E/E.mkv")
    await services.library.sync_movies()
    await services.store.update({"movie_delay_hours": 6})
    async with sessionmaker_() as s:
        e = (await s.execute(select(Movie).where(Movie.title == "E"))).scalar_one()
        e.include = False
        await s.commit()
    summary = await services.automation.run(budget=10)
    assert summary.queued == 1
    assert summary.skipped == {"unmonitored": 1, "waiting for delay": 1, "no source subtitle": 1, "excluded": 1}
    async with sessionmaker_() as s:
        titles = [r.title for r in (await s.execute(select(TranslationRequest))).scalars()]
    assert titles == ["A (2020)"]


async def test_automation_never_overwrites_and_budget_cursor(services, world, sessionmaker_):
    md = services.media / "movies"
    for name in "ABC":
        make_video(md / name, name, {"en": SRT_EN})
    (md / "B" / "B.he.srt").write_text("garbage that is not hebrew", encoding="utf-8")  # invalid but present
    for i, name in enumerate("ABC", start=1):
        world.add_movie(i, name, f"/movies/{name}/{name}.mkv")
    await services.library.sync_movies()
    s1 = await services.automation.run(budget=1)
    s2 = await services.automation.run(budget=1)
    s3 = await services.automation.run(budget=1)
    async with sessionmaker_() as s:
        titles = sorted(r.title for r in (await s.execute(select(TranslationRequest))).scalars())
    assert titles == ["A (2020)", "C (2020)"]  # B has a file at the output path: never overwritten automatically
    assert (s1.queued, s2.queued) == (1, 1) and s3.queued == 0


async def test_season_exclude_cascades(services, world, sessionmaker_):
    from app.models import Season

    tv = services.media / "tv" / "S"
    make_video(tv, "S.S01E01", {"en": SRT_EN})
    make_video(tv, "S.S02E01", {"en": SRT_EN})
    world.add_series(9, "S", "/tv/S", [(1, 1, "/tv/S/S.S01E01.mkv"), (2, 1, "/tv/S/S.S02E01.mkv")])
    await services.library.sync_shows()
    async with sessionmaker_() as s:
        season1 = (await s.execute(select(Season).where(Season.number == 1))).scalar_one()
        season1.include = False
        await s.commit()
    summary = await services.automation.run(budget=10)
    assert summary.queued == 1
    async with sessionmaker_() as s:
        req = (await s.execute(select(TranslationRequest))).scalar_one()
        ep = await s.get(Episode, req.episode_id)
    assert ep.season_number == 2 and req.title.startswith("S S02E01")


async def test_continuing_uses_the_file_next_to_the_video(services, world, sessionmaker_, client):
    video = await _sync_alpha(services, world, {"en.hi": SRT_EN})
    m = await _movie(sessionmaker_)
    async with sessionmaker_() as s:
        spec = RequestSpec(source_path=f"{video}::stream=2", target_lang="he", title="Alpha", media_type="movie", movie_id=m.id,
                           video_path=str(video), source_lang="en")
        req, _ = await create_request(s, services.store, spec)
        req.status = "cancelled"
        await s.commit()
    assert (await client.post(f"/api/requests/{req.id}/resume")).status_code == 200
    assert (await _req(sessionmaker_, req.id)).source_path.endswith("Alpha.en.hi.srt")
    assert (await services.translator.run(req.id)).status == "completed"


async def test_reading_a_video_shows_and_stops(services, world, sessionmaker_, monkeypatch):
    """The queue says why nothing moves yet, and stopping ends ffmpeg too."""
    video = await _sync_alpha(services, world, {})
    started, procs, real = asyncio.Event(), [], asyncio.create_subprocess_exec

    async def slow(*_args, **kw):
        procs.append(await real(sys.executable, "-c", "import time; time.sleep(60)", **kw))
        started.set()
        return procs[0]

    monkeypatch.setattr("app.connectors.probe.asyncio.create_subprocess_exec", slow)
    async with sessionmaker_() as s:
        req, _ = await create_request(s, services.store, RequestSpec(source_path=f"{video}::stream=2", target_lang="he", title="Alpha"))
    task = asyncio.create_task(services.translator.run(req.id))
    await asyncio.wait_for(started.wait(), 10)
    assert services.translator.phase(req.id) == "extracting"
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert procs[0].returncode is not None and services.translator.phase(req.id) is None


async def test_a_translation_with_sound_descriptions_is_named_like_one(services):
    from app.services import parser as P
    from app.services.translator import output_path_for

    def out(src, **kw):
        return Path(output_path_for(services.store, RequestSpec(source_path=src, target_lang="he", title="", video_path="/m/Alpha.mkv", **kw))).name

    assert out("/m/Alpha.en.hi.srt") == "Alpha.he.hi.srt"  # sound descriptions are kept by default
    assert out("/m/Alpha.en.sdh.srt") == "Alpha.he.hi.srt"
    assert out("/m/Alpha.en.hi.srt", options={"sdh_mode": "strip_tags"}) == "Alpha.he.srt"
    assert out("/m/Alpha.en.srt") == "Alpha.he.srt"
    assert out("/m/Alpha.mkv::stream=3", source_caption="sdh") == "Alpha.he.hi.srt"
    assert out("/m/Alpha.mkv::stream=3") == "Alpha.he.srt"
    await services.store.update({"sdh_mode": "skip", "subtitle_tag": "transarr"})
    assert out("/m/Alpha.en.hi.srt") == "Alpha.he.transarr.srt"
    await services.store.update({"sdh_mode": "translate"})
    name = out("/m/Alpha.en.hi.srt")
    assert name == "Alpha.he.hi.transarr.srt"
    assert P.parse_sidecar_name(name, "Alpha") == P.SidecarName("he", "sdh", ["transarr"])  # still counts as Hebrew
