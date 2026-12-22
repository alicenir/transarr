"""Subtitles from the sound: a title with no subtitle is listened to, written down, then translated as usual."""
import asyncio
import json

import httpx
from sqlalchemy import select

from app.models import StatDaily, TranslationLine, TranslationRequest
from app.services.listen import segments_to_cues, to_srt

from .conftest import make_video

ENGLISH = [
    "I never thought we would make it this far.",
    "Neither did I, but here we are, together again after all these years of waiting for the right moment.",
    "Let's go home.",
]


def test_segments_become_cues_with_long_ones_cut():
    cues = segments_to_cues([
        {"start": 1.0, "end": 3.0, "text": " Hello there. "},
        {"start": 3.0, "end": 16.0, "text": ENGLISH[1]},
        {"start": 16.0, "end": 16.0, "text": "Hi"},  # no length: gets a second
        {"start": 20, "end": 21, "text": "   "},
    ], offset_ms=600_000)
    assert cues[0] == (601_000, 603_000, "Hello there.")
    long = [c for c in cues if 603_000 <= c[0] < 616_000]
    assert len(long) >= 2 and long[-1][1] == 616_000  # cut in parts that share the segment's time
    assert all(len(line) <= 42 for c in long for line in c[2].split("\n"))
    assert cues[-1] == (616_000, 617_000, "Hi")
    assert all(a[1] <= b[0] for a, b in zip(cues, cues[1:]))
    assert to_srt(cues[:1]) == "1\n00:10:01,000 --> 00:10:03,000\nHello there.\n"


async def _no_subtitle_movie(services, world):
    make_video(services.media / "movies" / "Quiet", "Quiet")  # a video and nothing else
    world.add_movie(1, "Quiet", "/movies/Quiet/Quiet.mkv", added="2020-01-01T00:00:00Z")
    await services.library.sync_movies()


def _speech_server(heard: list):
    def handle(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/v1/audio/transcriptions" and req.headers["authorization"] == "Bearer stt-key-123"
        body = req.content.decode("latin-1")
        assert "verbose_json" in body and "whisper-1" in body
        heard.append(body)
        if len(heard) == 1:
            segs = [{"start": 1, "end": 3, "text": ENGLISH[0]}, {"start": 4, "end": 9, "text": ENGLISH[1]}]
        else:
            segs = [{"start": 2, "end": 4, "text": ENGLISH[2]}]
        return httpx.Response(200, json={"language": "english", "duration": 600.0, "segments": segs})
    return handle


async def _parts(video, workdir):
    out = []
    for i in range(2):
        p = workdir / f"part{i:03}.mp3"
        p.write_bytes(b"ID3 fake")
        out.append((p, i * 600.0))
    return out


async def test_title_without_subtitles_is_listened_to_then_translated(services, world, monkeypatch):
    heard: list = []
    world.extra["stt.test"] = _speech_server(heard)
    monkeypatch.setattr(services.translator.listener, "split", _parts)
    await services.store.update({"listen_mode": "auto", "listen_url": "http://stt.test/v1", "listen_api_key": "stt-key-123"})
    await _no_subtitle_movie(services, world)

    summary = await services.automation.run()
    assert summary.queued == 1
    services.translator.start()
    for _ in range(300):
        async with services.sessionmaker() as s:
            r = (await s.execute(select(TranslationRequest))).scalars().one()
        if r.status in ("completed", "needs_review", "failed"):
            break
        await asyncio.sleep(0.03)
    assert r.status in ("completed", "needs_review"), r.error
    assert r.source_path.endswith("::sound") and r.detected_lang == "en" and len(heard) == 2
    async with services.sessionmaker() as s:
        lines = list((await s.execute(select(TranslationLine).order_by(TranslationLine.position))).scalars())
        stats = list((await s.execute(select(StatDaily))).scalars())
    assert lines[0].start_ms == 1000 and lines[-1].start_ms == 602_000  # the second part starts ten minutes in
    assert all(ln.target for ln in lines)
    # 20 minutes at $0.006 a minute is on the request and on the month
    assert r.cost_usd >= 0.12 and sum(x.cost_usd for x in stats) >= 0.12
    assert (services.media / "movies" / "Quiet" / "Quiet.he.srt").exists()
    assert list((services.translator.listener.folder).glob("*.srt"))  # kept for next time


async def test_off_by_default_and_ask_needs_the_button(services, world, client, monkeypatch):
    world.extra["stt.test"] = _speech_server([])
    monkeypatch.setattr(services.translator.listener, "split", _parts)
    await _no_subtitle_movie(services, world)
    assert (await services.automation.run()).queued == 0  # off: nothing to translate from
    await services.store.update({"listen_mode": "ask", "listen_url": "http://stt.test/v1", "listen_api_key": "stt-key-123"})
    assert (await services.automation.run()).queued == 0  # ask: never on its own
    r = await client.post("/api/movies/1/translate", json={"source_path": "sound"})
    assert r.json()["queued"] == 1


async def test_without_a_service_it_says_so(services, world, client):
    await _no_subtitle_movie(services, world)
    await services.store.update({"listen_mode": "ask"})  # no OpenAI service and no address
    r = await client.post("/api/movies/1/translate", json={"source_path": "sound"})
    assert r.json() == {"queued": 0, "reason": "cannot listen"}
    assert json.loads((await client.get("/api/settings")).content)["listen_mode"] == "ask"
