"""Timing check: the maths on made-up sound, listening to a real file, and what the app does with the answer."""
import asyncio
import math
import random
import shutil
import wave
from array import array

import pytest
from sqlalchemy import select

from app.models import Subtitle, TranslationLine, TranslationRequest
from app.services import parser as P
from app.services import sync
from app.services.translator import render

from .conftest import make_video
from .test_translator import _movie


def _talk(minutes=40, seed=3):
    """Lines the way people talk: bursts with pauses of different lengths."""
    rnd, t, out = random.Random(seed), 20_000, []
    while t < minutes * 60_000:
        length = rnd.randint(900, 3800)
        out.append((t, t + length))
        t += length + rnd.choice([80, 300, 700, 1500, 4000, 9000])
    return out


def _hear(talk, starts, seed=5):
    """A loudness curve for each sample: louder while someone talks, with a lot of noise."""
    rnd, out = random.Random(seed), []
    for at in starts:
        curve = [(1.0 if any(s <= at + i * sync.FRAME < e for s, e in talk) else -0.6) + rnd.gauss(0, 0.8)
                 for i in range(sync.WINDOW // sync.FRAME)]
        out.append((at, curve))
    return out


TALK = _talk()


def _check(lines):
    return sync.analyse(_hear(TALK, sync.pick_windows(sorted(lines))), sorted(lines))


def test_a_subtitle_that_fits():
    t = _check(TALK)
    assert t.state == "ok" and abs(t.offset_ms) <= 100 and "fit" in t.text()


@pytest.mark.parametrize("ms", [2100, -3400, 41_000])
def test_a_constant_shift_is_measured(ms):
    t = _check([(s + ms, e + ms) for s, e in TALK])
    assert t.state == "off" and t.speed == 1.0 and abs(t.offset_ms + ms) <= 100
    assert ("late" if ms > 0 else "early") in t.text()


def test_another_speed_is_recognised():
    """Made for 25 pictures a second: the lines run ahead more and more."""
    t = _check([(int(s * 23.976 / 25), int(e * 23.976 / 25)) for s, e in TALK])
    assert t.state == "off" and t.speed == pytest.approx(25 / 23.976) and "drift" in t.text()
    s = TALK[-1][0]
    assert abs(sync.moved(int(s * 23.976 / 25), t.view()) - s) < 200


def test_a_missing_scene_is_not_corrected():
    half = TALK[len(TALK) // 2][0]
    t = _check([(s + 8000, e + 8000) if s > half else (s, e) for s, e in TALK])
    assert t.state == "cut"


def test_another_film_gives_no_answer():
    assert _check(_talk(seed=99)).state == "unknown"
    assert sync.analyse([], TALK).state == "unknown"


def test_only_speech_counts():
    lines = [(0, 900, "[door slams]"), (1000, 1900, "♪ la la ♪"), (2000, 2900, "[sighs] Fine."), (3000, 3900, "(MUSIC)"), (4000, 4900, "...")]
    assert sync.spoken(lines) == [(2000, 2900)]


def test_corrections_add_up_and_go_back():
    a, b = {"speed": 1.001, "offset_ms": 1500}, {"speed": 24 / 25, "offset_ms": -700}
    both = sync.combine(a, b)
    for ms in (0, 61_000, 5_400_000):
        assert abs(sync.moved(ms, both) - sync.moved(sync.moved(ms, a), b)) <= 2
        assert abs(sync.moved(sync.moved(ms, both), both, back=True) - ms) <= 1


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
async def test_listening_to_a_real_file(tmp_path):
    talk = _talk(minutes=5)
    pcm = array("h", bytes(2 * 8000 * 310))
    for s, e in talk:
        for i in range(s * 8, min(len(pcm), e * 8)):
            pcm[i] = int(9000 * math.sin(i * 0.9))
    with wave.open(str(tmp_path / "v.wav"), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(8000)
        w.writeframes(pcm.tobytes())
    t = await sync.check(str(tmp_path / "v.wav"), [(s + 2500, e + 2500, "Hello") for s, e in talk])
    assert t.state == "off" and abs(t.offset_ms + 2500) <= 150
    (tmp_path / "broken.mkv").write_bytes(b"not a video")
    assert (await sync.check(str(tmp_path / "broken.mkv"), [(s, e, "Hello") for s, e in talk])).state == "unknown"


# ---------------------------------------------------------------- in the app
OFF = sync.Timing("off", -2000, 1.0, 0.4, -2000, -2000)


async def _queued(services, world, sessionmaker_, monkeypatch, *found):
    """A film whose timing checks give these answers, one after the other."""
    calls = []

    async def check(video, lines):
        calls.append(lines)
        return found[min(len(calls), len(found)) - 1]

    monkeypatch.setattr(sync, "check", check)
    srt = "".join(f"{i}\n00:00:{i * 4:02d},000 --> 00:00:{i * 4 + 2:02d},900\nThis is English sentence number {i}.\n\n" for i in range(1, 8))
    video = make_video(services.media / "movies" / "Alpha", "Alpha", {"en": srt})
    world.add_movie(1, "Alpha", "/movies/Alpha/Alpha.mkv")
    await services.library.sync_movies()
    await services.automation.queue_movie((await _movie(sessionmaker_)).id, "manual", respect_rules=False)
    async with sessionmaker_() as s:
        return video, (await s.execute(select(TranslationRequest.id))).scalar_one(), calls


async def _starts(sessionmaker_, rid):
    async with sessionmaker_() as s:
        q = select(TranslationLine.start_ms).where(TranslationLine.request_id == rid).order_by(TranslationLine.position)
        return list((await s.execute(q)).scalars())


async def test_wrong_timing_stops_before_anything_is_paid(services, world, sessionmaker_, monkeypatch, client):
    video, rid, calls = await _queued(services, world, sessionmaker_, monkeypatch, OFF)
    r = await services.translator.run(rid)
    assert r.status == "failed" and "2.0 seconds too late" in r.error and "timing corrected" in r.error
    assert not world.llm_calls and len(calls) == 1
    log = (await client.get("/api/log")).json()["items"][0]
    assert log["action"] == "retry" and log["action_ref"] == str(rid)
    # continuing corrects it, without listening again
    assert (await client.post(f"/api/requests/{rid}/resume")).status_code == 200
    r = await services.translator.run(rid)
    assert r.status == "completed" and len(calls) == 1
    assert (await _starts(sessionmaker_, rid))[0] == 2000
    assert "00:00:02,000 -->" in video.with_name("Alpha.he.srt").read_text(encoding="utf-8")
    assert "00:00:04,000 -->" in video.with_name("Alpha.en.srt").read_text(encoding="utf-8")  # the source stays as it is


async def test_continue_without_correcting(services, world, sessionmaker_, monkeypatch, client):
    _, rid, _ = await _queued(services, world, sessionmaker_, monkeypatch, OFF)
    await services.translator.run(rid)
    await client.post(f"/api/requests/{rid}/resume", json={"fix_timing": False})
    assert (await services.translator.run(rid)).status == "completed"
    assert (await _starts(sessionmaker_, rid))[0] == 4000


async def test_a_better_subtitle_is_checked_again(services, world, sessionmaker_, monkeypatch, client):
    video, rid, calls = await _queued(services, world, sessionmaker_, monkeypatch, OFF, sync.Timing("ok"))
    await services.translator.run(rid)
    src = video.with_name("Alpha.en.srt")
    src.write_text(src.read_text(encoding="utf-8") + "9\n00:00:50,000 --> 00:00:52,000\nThe last one.\n", encoding="utf-8")
    await client.post(f"/api/requests/{rid}/resume")
    assert (await services.translator.run(rid)).status == "completed" and len(calls) == 2
    assert (await _starts(sessionmaker_, rid))[0] == 4000  # the old correction isn't used for the new file


async def _add_track(services, sessionmaker_, monkeypatch, video, lang="en"):
    """An English track inside the video, with other words than the file next to it, so only the sound can compare them."""
    from app.services import translator as T

    await services.store.update({"use_embedded_subtitles": True})
    m = await _movie(sessionmaker_)
    async with sessionmaker_() as s:
        s.add(Subtitle(movie_id=m.id, kind="embedded", path=f"{video}::stream=3", lang=lang, caption="none", fmt="subrip"))
        await s.commit()
    real = T.resolve_source

    async def fake(path, folder):
        if "::stream=" in path:
            return P.parse_subtitle_text(video.with_name("Alpha.en.srt").read_text("utf-8")
                                         .replace("00:00:04,000", "00:00:03,000").replace("This is English sentence", "Some wholly other words for line"), "srt")
        return await real(path, folder)

    monkeypatch.setattr(T, "resolve_source", fake)


CUT = sync.Timing("cut")


@pytest.mark.parametrize("found", [CUT, OFF])
async def test_a_file_that_does_not_fit_gives_way_to_the_track_in_the_video(services, world, sessionmaker_, monkeypatch, client, found):
    video, rid, calls = await _queued(services, world, sessionmaker_, monkeypatch, found)
    await _add_track(services, sessionmaker_, monkeypatch, video)
    r = await services.translator.run(rid)
    assert r.status == "completed", (r.error, r.source_path)
    assert r.error is None and r.source_path.endswith("::stream=3") and len(calls) == 1
    assert (await _starts(sessionmaker_, rid))[0] == 3000
    assert video.with_name("Alpha.he.srt").exists()
    assert "inside the video" in str((await client.get("/api/log")).json()["items"])


@pytest.mark.parametrize("button", ["resume", "retry"])
async def test_one_that_already_stopped_uses_the_track_too(services, world, sessionmaker_, monkeypatch, client, button):
    video, rid, _ = await _queued(services, world, sessionmaker_, monkeypatch, CUT)
    assert (await services.translator.run(rid)).status == "failed"
    await _add_track(services, sessionmaker_, monkeypatch, video)
    assert (await client.post(f"/api/requests/{rid}/{button}")).status_code == 200
    r = await services.translator.run(rid)
    assert r.status == "completed" and r.source_path.endswith("::stream=3")


async def test_only_a_track_in_the_same_language_and_when_allowed(services, world, sessionmaker_, monkeypatch):
    video, rid, _ = await _queued(services, world, sessionmaker_, monkeypatch, CUT)
    await _add_track(services, sessionmaker_, monkeypatch, video, lang="nl")
    assert (await services.translator.run(rid)).status == "failed"
    await _add_track(services, sessionmaker_, monkeypatch, video)
    await services.store.update({"use_embedded_subtitles": False})
    await services.translator.reset_for_retry(rid)
    assert (await services.translator.run(rid)).status == "failed"
    assert not world.llm_calls


async def test_the_check_can_be_turned_off(services, world, sessionmaker_, monkeypatch):
    await services.store.update({"check_timing": False})
    _, rid, calls = await _queued(services, world, sessionmaker_, monkeypatch, OFF)
    assert (await services.translator.run(rid)).status == "completed" and not calls


async def test_check_correct_and_undo_a_finished_title(services, world, sessionmaker_, monkeypatch, client):
    video, rid, calls = await _queued(services, world, sessionmaker_, monkeypatch, sync.Timing("ok"), OFF)
    out = video.with_name("Alpha.he.srt")
    assert (await client.post(f"/api/requests/{rid}/timing")).status_code == 409  # not finished yet
    await services.translator.run(rid)
    before = out.read_text(encoding="utf-8")
    assert (await client.post(f"/api/requests/{rid}/timing/fix")).status_code == 409  # it fits, nothing to correct
    answer, gate = sync.check, asyncio.Event()

    async def slow(video, lines):
        await gate.wait()
        return await answer(video, lines)

    monkeypatch.setattr(sync, "check", slow)
    assert (await client.post(f"/api/requests/{rid}/timing")).status_code == 200
    assert (await client.get(f"/api/requests/{rid}")).json()["phase"] == "timing"
    assert (await client.post(f"/api/requests/{rid}/timing/fix")).status_code == 409  # still listening
    task = services.translator._checks[rid]
    gate.set()
    await task
    d = (await client.get(f"/api/requests/{rid}")).json()
    assert d["phase"] is None and d["timing"]["state"] == "off" and not d["timing"]["moved"]
    paid = len(world.llm_calls)
    assert (await client.post(f"/api/requests/{rid}/timing/fix")).json()["saved"]
    d = (await client.get(f"/api/requests/{rid}")).json()
    assert d["timing"] == {"state": None, "text": "", "moved": True} and d["lines"][0]["start_ms"] == 2000
    assert "00:00:02,000 -->" in out.read_text(encoding="utf-8")
    assert (await client.post(f"/api/requests/{rid}/timing/undo")).json()["saved"]
    assert out.read_text(encoding="utf-8") == before and len(world.llm_calls) == paid
    assert (await client.get(f"/api/requests/{rid}")).json()["timing"] is None


async def test_lines_moved_to_before_the_start(services, sessionmaker_):
    req = TranslationRequest(target_lang="en", output_path="x.srt", source_path="x.srt", title="x", media_type="file")
    lines = [TranslationLine(position=1, start_ms=-3000, end_ms=-500, source="a", target="Gone"),
             TranslationLine(position=2, start_ms=-500, end_ms=1500, source="b", target="Shown")]
    text = render(req, lines, services.store)
    assert "Gone" not in text and "00:00:00,000 --> 00:00:01,500" in text
