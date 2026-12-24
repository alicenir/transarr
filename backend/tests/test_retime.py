"""Exact timing in the app: before translating, for a finished title, and for files without a history."""
import json
import shutil
import subprocess

import pytest
from sqlalchemy import delete, select

from app.connectors import probe as probe_mod
from app.models import Episode, Subtitle, TranslationLine, TranslationRequest
from app.services import parser as P
from app.services import sync
from app.services import translator as T

from .conftest import make_video
from .test_align import MOVES, _episode, _other, _track
from .test_translator import _movie

EP = _episode(3, 120)
MOVE = MOVES["wandering"]
OK, OFF = sync.Timing("ok"), sync.Timing("off", -2000, 1.0, 0.4, -2000, -2000)


def _srt(lines):
    return "".join(f"{i}\n{sync._stamp(s)} --> {sync._stamp(e)}\n{t}\n\n" for i, (s, e, t) in enumerate(lines, start=1))


OURS = [(s, e, t.replace("<i>", "")) for s, e, t in _other(EP, MOVE)]
TRUTH = _track(EP)


@pytest.fixture
async def film(services, world, sessionmaker_, monkeypatch):
    """A film with an English file that is off, and the right times inside the video. The sound agrees with the track."""
    heard = []

    async def check(video, lines):
        heard.append(lines)
        return services.sound[min(len(heard), len(services.sound)) - 1]

    services.sound = [OK]
    services.track = TRUTH
    monkeypatch.setattr(sync, "check", check)
    real = T.resolve_source

    async def resolve(path, folder):
        if "::stream=" in path:
            if services.track is None:
                raise RuntimeError("ffmpeg extraction failed")
            return P.parse_subtitle_text(_srt(services.track), "srt")
        return await real(path, folder)

    monkeypatch.setattr(T, "resolve_source", resolve)
    async def probe(path, cache=None):
        return probe_mod.ProbeResult(subtitles=[probe_mod.SubStream(2, "subrip", "en")])

    monkeypatch.setattr(probe_mod, "probe", probe)
    await services.store.update({"use_embedded_subtitles": True})
    video = make_video(services.media / "movies" / "Alpha", "Alpha", {"en": _srt(OURS)})
    world.add_movie(1, "Alpha", "/movies/Alpha/Alpha.mkv")
    await services.library.sync_movies()
    services.heard = heard
    return video, (await _movie(sessionmaker_)).id


async def _translate(services, sessionmaker_, mid):
    await services.automation.queue_movie(mid, "manual", respect_rules=False)
    async with sessionmaker_() as s:
        rid = (await s.execute(select(TranslationRequest.id))).scalar_one()
    return await services.translator.run(rid)


def _right(path, share=0.95):
    """How well the lines of this file are in their place."""
    cues = P.parse_subtitle_file(path).cues
    off = sorted(abs(c.start_ms - t[0]) for c, t in zip(cues, TRUTH))
    return len(cues) == len(TRUTH) and off[int(len(off) * share)] == 0 and off[-1] <= 1000


async def _match(services, client, url):
    r = await client.post(url)
    assert r.status_code == 200, r.text
    for t in list(services.retimer.busy.values()):
        await t


async def test_a_translation_gets_the_times_of_the_track(services, sessionmaker_, client, film):
    video, mid = film
    r = await _translate(services, sessionmaker_, mid)
    assert r.status in ("completed", "needs_review") and r.source_path.endswith("Alpha.en.srt")
    out = video.with_name("Alpha.he.srt")
    assert _right(out) and services.heard == [TRUTH]  # and that track was held against the sound once
    d = (await client.get(f"/api/requests/{r.id}")).json()
    assert d["timing"]["state"] == "ok" and d["timing"]["moved"] and "exact times" in d["timing"]["text"]
    # it can go back, and forth again
    assert (await client.post(f"/api/requests/{r.id}/timing/undo")).json()["saved"]
    assert [c.start_ms for c in P.parse_subtitle_file(out).cues] == [s for s, _, _ in OURS]
    await services.translator.check_timing_now(r.id)
    d = (await client.get(f"/api/requests/{r.id}")).json()
    assert d["timing"]["state"] == "off" and "lines were off compared with" in d["timing"]["text"]
    assert (await client.post(f"/api/requests/{r.id}/timing/fix")).json()["saved"] and _right(out)
    await services.translator.check_timing_now(r.id)
    assert (await client.get(f"/api/requests/{r.id}")).json()["timing"]["state"] == "ok"


async def test_translating_again_takes_them_again(services, sessionmaker_, film):
    video, mid = film
    r = await _translate(services, sessionmaker_, mid)
    await services.translator.reset_for_retry(r.id)
    await services.translator.run(r.id)
    assert _right(video.with_name("Alpha.he.srt"))


async def test_a_track_that_does_not_fit_the_sound_is_not_trusted(services, sessionmaker_, film):
    services.sound = [OFF, OK]  # the track, then the file
    video, mid = film
    r = await _translate(services, sessionmaker_, mid)
    assert [c.start_ms for c in P.parse_subtitle_file(video.with_name("Alpha.he.srt")).cues] == [s for s, _, _ in OURS]
    assert len(services.heard) == 2 and json.loads(r.options_json)["track_off"]


async def test_file_and_track_both_wrong_stops_before_paying(services, sessionmaker_, world, film):
    services.sound = [OFF]
    r = await _translate(services, sessionmaker_, film[1])
    assert r.status == "failed" and "too late" in r.error and not world.llm_calls


@pytest.mark.parametrize("why", ["switched off", "can't be read", "other words"])
async def test_without_a_usable_track_the_sound_decides(services, sessionmaker_, film, why):
    if why == "switched off":
        await services.store.update({"match_track": False})
    services.track = None if why == "can't be read" else _track(_episode(77, 120)) if why == "other words" else TRUTH
    video, mid = film
    r = await _translate(services, sessionmaker_, mid)
    assert r.status in ("completed", "needs_review") and len(services.heard) == 1 and len(services.heard[0]) == len(OURS)
    assert not _right(video.with_name("Alpha.he.srt"))


async def test_one_press_corrects_a_finished_title(services, sessionmaker_, client, world, film):
    video, mid = film
    await services.store.update({"match_track": False})
    r = await _translate(services, sessionmaker_, mid)  # the way older versions did it
    await services.store.update({"match_track": True})
    out, paid = video.with_name("Alpha.he.srt"), len(world.llm_calls)
    assert not _right(out)
    await _match(services, client, f"/api/movies/{mid}/match-timing")
    assert _right(out) and len(world.llm_calls) == paid
    assert (await client.get("/api/matching")).json() == {"paths": []}
    log = (await client.get("/api/log")).json()["items"][0]
    assert "timing was corrected" in log["title"] and "Corrected." in log["hint"]
    async with sessionmaker_() as s:
        lines = (await s.execute(select(TranslationLine.start_ms).where(TranslationLine.request_id == r.id)
                                 .order_by(TranslationLine.position))).scalars().all()
    assert lines == [c.start_ms for c in P.parse_subtitle_file(out).cues]


async def test_a_file_whose_history_was_cleared(services, sessionmaker_, client, film):
    """Its Hebrew words are not in the track. It borrows those of the English file it was made from."""
    video, mid = film
    await services.store.update({"match_track": False, "add_credit": True})
    await _translate(services, sessionmaker_, mid)
    await services.store.update({"match_track": True})
    async with sessionmaker_() as s:
        await s.execute(delete(TranslationLine))
        await s.execute(delete(TranslationRequest))
        await s.commit()
    out = video.with_name("Alpha.he.srt")
    before = out.read_bytes()
    words = [c.text for c in P.parse_subtitle_file(out).cues]
    await _match(services, client, f"/api/movies/{mid}/match-timing")
    cues = P.parse_subtitle_file(out).cues
    assert sorted(c.text for c in cues) == sorted(words)
    truth = {s for s, _, _ in TRUTH}
    assert sum(c.start_ms in truth for c in cues) >= len(TRUTH) * 0.95
    kept = (await client.get("/api/kept")).json()["files"]
    assert len(kept) == 1 and kept[0]["by_us"]
    now = out.read_bytes()
    await _match(services, client, f"/api/movies/{mid}/match-timing")  # nothing left to correct
    assert out.read_bytes() == now and len((await client.get("/api/kept")).json()["files"]) == 1
    assert "the timing fits" in (await client.get("/api/log")).json()["items"][0]["title"]
    assert (await client.post(f"/api/kept/{kept[0]['id']}/put-back")).status_code == 200
    assert out.read_bytes() == before


async def test_somebody_elses_file_falls_back_to_the_sound(services, sessionmaker_, client, film):
    video, mid = film
    out = video.with_name("Alpha.he.srt")
    out.write_text(_srt([(s + 5333, e + 5333, "שלום לכולם") for s, e, _ in TRUTH]), encoding="utf-8")
    await services.library.rescan(movie_id=mid)
    services.sound = [sync.Timing("off", -5300, 1.0, 0.4, -5300, -5300)]
    await _match(services, client, f"/api/movies/{mid}/match-timing")
    assert abs(P.parse_subtitle_file(out).cues[0].start_ms - TRUTH[0][0]) == 33


async def test_nothing_to_correct_says_so(services, client, film):
    assert (await client.post(f"/api/movies/{film[1]}/match-timing")).status_code == 409


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
async def test_a_season_with_real_videos(services, world, sessionmaker_, client, monkeypatch, tmp_path):
    """Nothing pretended but the library: real MKV files with a subtitle inside, found and read by ffmpeg."""
    folder = services.media / "tv" / "Show"
    folder.mkdir(parents=True)
    truths = {}
    for n in (1, 2):
        ep = _episode(40 + n, 60)
        truths[n] = ep
        (tmp_path / "t.srt").write_text(_srt(_track(ep)), encoding="utf-8")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono", "-i", str(tmp_path / "t.srt"),
                        "-map", "0:a", "-map", "1:s", "-t", str(ep[-1][1] // 1000 + 5), "-c:a", "flac", "-c:s", "srt",
                        "-metadata:s:s:0", "language=eng", str(folder / f"Show.S01E0{n}.mkv")], check=True)
        ours = _other(ep, MOVES["another speed"], n)
        (folder / f"Show.S01E0{n}.en.srt").write_text(_srt(ours), encoding="utf-8")
        (folder / f"Show.S01E0{n}.he.srt").write_text(_srt([(s, e, "שלום לכולם") for s, e, _ in ours]), encoding="utf-8")
    await services.store.update({"use_embedded_subtitles": True})
    world.add_series(9, "Show", "/tv/Show", [(1, n, f"/tv/Show/Show.S01E0{n}.mkv") for n in (1, 2)])
    await services.library.sync_shows()
    async with sessionmaker_() as s:
        eid = (await s.execute(select(Episode.id).where(Episode.episode_number == 1))).scalar_one()
        assert (await s.execute(select(Subtitle.path).where(Subtitle.kind == "embedded"))).scalars().all()
    await _match(services, client, f"/api/episodes/{eid}/match-timing?season=true")
    for n, ep in truths.items():
        cues = P.parse_subtitle_file(folder / f"Show.S01E0{n}.he.srt").cues
        off = sorted(abs(c.start_ms - s) for c, (s, _, _) in zip(cues, ep))
        assert off[int(len(off) * 0.95)] == 0 and off[-1] <= 1000
