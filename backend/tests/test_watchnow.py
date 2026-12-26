"""Watch now: the part someone is about to see comes first, is saved early, and never passes for a whole translation."""
import asyncio
import json
from types import SimpleNamespace as NS

import httpx
import pytest
from sqlalchemy import select

from app.connectors import mediaserver as ms
from app.models import KeptFile, Movie, Service, TranslationLine, TranslationRequest, WrittenFile
from app.services import ahead
from app.services.watchnow import CannotWatch, owner_of, subtitle_in

from .conftest import HE_WORDS, make_video

MIN = 60_000


def _ts(s: int) -> str:
    return f"{s // 3600:02}:{s // 60 % 60:02}:{s % 60:02},000"


FILM = "".join(f"{i}\n{_ts(i * 30)} --> {_ts(i * 30 + 3)}\nThis is English sentence number {i} for testing.\n\n" for i in range(1, 201))  # 100 minutes


# ---------------------------------------------------------------- the pure part
def _line(n, status="pending"):
    return NS(start_ms=n * MIN, end_ms=n * MIN + 1000, status=status)


def test_the_minute_on_the_screen_goes_first_and_what_was_missed_last():
    batches = [[_line(0), _line(9)], [_line(10), _line(19)], [_line(20), _line(29)]]
    assert ahead.in_order(batches, 12 * MIN) == [batches[1], batches[2], batches[0]]
    assert ahead.in_order(batches, 0) == batches


def test_ready_up_to_the_first_line_that_is_missing():
    lines = [_line(1), _line(2, "ok"), _line(3, "passthrough"), _line(4), _line(5, "ok")]
    assert ahead.ready_until(lines, 90_000) == 4 * MIN  # the gap before the start doesn't count
    assert ahead.ready_until(lines, 0) == 1 * MIN
    assert ahead.ready_until([_line(1, "ok"), _line(2, "flagged")], 0) == 2 * MIN + 1000
    assert ahead.ready_until([], 5) == 5


def test_saved_again_only_when_it_is_worth_it():
    assert not ahead.worth_saving(5 * MIN, 0, 10 * MIN, 90 * MIN)
    assert ahead.worth_saving(10 * MIN, 0, 10 * MIN, 90 * MIN)
    assert ahead.worth_saving(90 * MIN, 85 * MIN, 10 * MIN, 90 * MIN)  # the end
    assert not ahead.worth_saving(90 * MIN, 90 * MIN, 10 * MIN, 90 * MIN)
    assert [ahead.clock(x) for x in (0, 65_000, 3_725_000)] == ["0:00", "1:05", "1:02:05"]


def test_which_title_is_on():
    a, b = Movie(id=1, file_path="/media/Alpha (2020)/movie.mkv"), Movie(id=2, file_path="/media/Beta (2020)/movie.mkv")
    assert owner_of("D:\\Films\\Beta (2020)\\Movie.mkv", [a, b]) is b
    assert owner_of("/x/Gamma/movie.mkv", [a, b]) is None  # two with that name, neither in that folder: no guessing
    assert owner_of("/x/other.mkv", [a, b]) is None


def test_our_subtitle_among_jellyfins():
    streams = [{"Type": "Audio", "Index": 1}, {"Type": "Subtitle", "Index": 2, "Language": "eng"},
               {"Type": "Subtitle", "Index": 3, "Language": "heb"},
               {"Type": "Subtitle", "Index": 4, "Language": "heb", "IsExternal": True, "Path": "/nas/Alpha.he.srt"}]
    assert subtitle_in(streams, "he", "/media/Alpha.he.srt") == 4
    assert subtitle_in(streams, "he") == 4 and subtitle_in(streams[:3], "he") == 3
    assert subtitle_in(streams, "he", "/media/Beta.he.srt") is None and subtitle_in(streams, "fr") is None


# ---------------------------------------------------------------- the whole way
async def _film(services, world, subs=None, name="Alpha", **settings):
    video = make_video(services.media / "movies" / f"{name} (2020)", name, subs or {"en": FILM})
    world.add_movie(len(world.movies) + 1, name, f"/movies/{name} (2020)/{name}.mkv")
    await services.library.sync_movies()
    await services.store.update({"check_timing": False, **settings})
    async with services.sessionmaker() as s:
        return video, (await s.execute(select(Movie).where(Movie.title == name))).scalar_one()


def _notes(services):
    """What was on the disk each time a part was saved."""
    seen = []

    async def saved(rid, start, until, first, whole):
        async with services.sessionmaker() as s:
            req = await s.get(TranslationRequest, rid)
        with open(req.output_path, encoding="utf-8") as f:
            seen.append(NS(start=start, until=until, first=first, whole=whole, text=f.read()))
    services.translator.on_saved = saved
    return seen


async def _done(services, rid, tries=2000):  # it ends as soon as it is done; a slow computer gets the time it needs
    for _ in range(tries):
        async with services.sessionmaker() as s:
            req = await s.get(TranslationRequest, rid)
        if req.status not in ("pending", "in_progress") and not services.translator.is_running(rid):
            await asyncio.sleep(0.05)
            return req
        await asyncio.sleep(0.02)
    raise AssertionError(f"still {req.status}")


async def test_the_start_is_saved_before_the_rest(services, world, client):
    _, m = await _film(services, world)
    seen = _notes(services)
    r = await client.post("/api/watch", json={"movie_id": m.id})
    assert r.status_code == 200, r.text
    req = await _done(services, r.json()["id"])  # no worker is running: it starts by itself
    assert req.status == "completed" and req.trigger == "manual" and req.queue_order == -1
    assert "watch" not in json.loads(req.options_json or "{}")  # translating it again later is an ordinary translation
    first, last = seen[0], seen[-1]
    assert first.first and not first.whole and first.until >= 10 * MIN
    assert HE_WORDS in first.text and "number 200 for testing" in first.text  # what isn't ready stays readable
    assert last.whole and not last.first and "English" not in last.text
    assert [s.until for s in seen] == sorted(s.until for s in seen)
    async with services.sessionmaker() as s:
        assert not (await s.execute(select(KeptFile))).scalars().all()  # our own first part isn't an old file to keep
        assert (await s.execute(select(WrittenFile))).scalar_one().path == req.output_path


async def test_it_begins_at_the_minute_that_is_on(services, world, client):
    video, m = await _film(services, world)
    jf = Jelly(world, services, video, at=50 * MIN)
    await services.store.update({"jellyfin_url": "http://jelly.test", "jellyfin_api_key": "k-123456789"})
    services.watch.pause = 0.01
    rid = (await client.post("/api/watch", json={"movie_id": m.id})).json()["id"]
    await _done(services, rid)
    firsts = [c["cues"][0]["id"] for c in world.llm_calls if c.get("cues")]
    assert 76 <= firsts[0] <= 100  # the batch that holds minute 50
    assert firsts[-1] < 76  # the beginning came last
    assert any("is ready up to" in t for t in jf.said) and not jf.started  # reloading is off: only a line on the screen


async def test_a_busy_queue_does_not_hold_it_up(services, world, client):
    _, a = await _film(services, world)
    gate, real = asyncio.Event(), services.translator.run
    await services.automation.queue_movie(a.id, "manual", respect_rules=False)
    _, b = await _film(services, world, name="Beta")
    started = []

    async def run(rid):
        started.append(rid)
        if rid == 1:
            await gate.wait()
        return await real(rid)
    services.translator.run = run
    services.translator.concurrency = 1
    services.translator.start()
    await asyncio.sleep(0.05)
    rid = (await client.post("/api/watch", json={"movie_id": b.id})).json()["id"]
    req = await _done(services, rid)
    assert req.status == "completed" and started.count(rid) == 1 and services.translator.is_running(1)
    gate.set()
    assert (await _done(services, 1)).status == "completed"


async def test_stopping_halfway_takes_the_first_part_away(services, world, client):
    video, m = await _film(services, world)
    out = video.with_name("Alpha.he.srt")
    seen = _notes(services)
    real = services.translator._save_ahead

    async def hold(session, req, lines):
        await real(session, req, lines)
        if out.exists():
            await asyncio.sleep(30)
    services.translator._save_ahead = hold
    rid = (await client.post("/api/watch", json={"movie_id": m.id})).json()["id"]
    await _wait(lambda: seen)
    under_way = (await client.get("/api/watch")).json()
    assert out.exists() and under_way[0]["id"] == rid and under_way[0]["watch"]["until"] >= 10 * MIN
    await services.translator.cancel(rid)
    req = await _done(services, rid)
    assert req.status == "cancelled" and not out.exists()
    async with services.sessionmaker() as s:
        assert not (await s.execute(select(WrittenFile))).scalars().all()
        assert not any(x.lang == "he" for x in (await s.get(Movie, m.id)).subtitles)


async def test_a_failure_takes_it_away_too_and_a_changed_file_stays(services, world, client):
    video, m = await _film(services, world)
    out, seen = video.with_name("Alpha.he.srt"), _notes(services)
    async def boom(*a, **k):
        raise RuntimeError("broken")
    services.translator._finish = boom
    rid = (await client.post("/api/watch", json={"movie_id": m.id})).json()["id"]
    assert (await _done(services, rid)).status == "failed" and seen and not out.exists()
    # someone put their own file there in the meantime: that one is theirs
    async with services.sessionmaker() as s:
        req = await s.get(TranslationRequest, rid)
        req.options_json = json.dumps({"watch": {"from": 0, "step": 1, "until": 5}})
        s.add(WrittenFile(path=str(out), sha="ours", target_lang="he", title="Alpha", group_key="x", kind="movie"))
        out.write_text("theirs", encoding="utf-8")
        await services.translator._drop_ahead(s, req)
        await s.commit()
    assert out.read_text(encoding="utf-8") == "theirs"


async def test_a_file_that_is_there_is_never_half_replaced(services, world, client):
    # a file with the Hebrew name that isn't Hebrew: the title counts as missing, but the name is taken
    video, m = await _film(services, world, {"en": FILM, "he": FILM})
    r = await client.post("/api/watch", json={"movie_id": m.id})
    assert r.status_code == 409 and "already exists" in r.json()["detail"]
    # it turned up after the translation was queued
    out = video.with_name("Alpha.he.srt")
    out.unlink()
    await services.library.rescan(movie_id=m.id, force=True)
    await services.automation.queue_movie(m.id, "manual", respect_rules=False)
    out.write_text("theirs", encoding="utf-8")
    seen = _notes(services)
    rid = (await client.post("/api/watch", json={"movie_id": m.id})).json()["id"]
    await _done(services, rid)
    await _wait(lambda: seen)  # told just after it is done
    assert [x.whole for x in seen] == [True]  # no first part over it


async def test_half_price_and_reading_first_are_skipped(services, world, client):
    _, m = await _film(services, world, context_level="full", batch_api="everything")
    rid = (await client.post("/api/watch", json={"movie_id": m.id})).json()["id"]
    assert (await _done(services, rid)).status == "completed"
    assert not any(c.get("task") == "read_story" for c in world.llm_calls)


async def test_it_says_why_it_cannot_start(services, world, client):
    _, m = await _film(services, world, {"en": FILM, "he": "".join(f"{i}\n{_ts(i)} --> {_ts(i + 1)}\nשלום לכולם, מה שלומכם היום?\n\n" for i in range(1, 9))})
    say = lambda r: (r.status_code, r.json()["detail"])  # noqa: E731
    assert say(await client.post("/api/watch", json={"movie_id": m.id})) == (409, "This title already has its subtitle.")
    assert (await client.post("/api/watch", json={})).status_code == 422
    await services.store.update({"queue_paused": True})
    assert "paused" in say(await client.post("/api/watch", json={"movie_id": m.id}))[1]
    await services.store.update({"queue_paused": False, "watch_mode": "off"})
    assert "switched off" in say(await client.post("/api/watch", json={"movie_id": m.id}))[1]


# ---------------------------------------------------------------- Plex, Jellyfin and the television
class Jelly:
    """A Jellyfin with one television. ``obeys``: it shows the subtitle it is told to."""

    def __init__(self, world, services, video, at=0, obeys=True):
        self.video, self.at, self.obeys = video, at, obeys
        self.said, self.started, self.subtitle, self.on, self.refused = [], [], None, True, False
        world.extra["jelly.test"] = self.answer

    def streams(self):
        heb = self.video.with_name("Alpha.he.srt")
        return [{"Type": "Video", "Index": 0}, {"Type": "Audio", "Index": 1}, {"Type": "Audio", "Index": 2},
                *([{"Type": "Subtitle", "Index": 3, "Language": "heb", "IsExternal": True, "Path": f"/nas/{heb.name}"}] if heb.exists() else [])]

    def answer(self, req: httpx.Request) -> httpx.Response:
        path, q = req.url.path, dict(req.url.params)
        if self.refused:
            return httpx.Response(401)
        if path == "/Sessions":
            item = {"Id": "i1", "Type": "Movie", "Path": f"/nas/{self.video.name}", "RunTimeTicks": 100 * MIN * 10_000, "MediaStreams": self.streams()}
            tv = {"Id": "s1", "DeviceName": "Living room", "SupportsMediaControl": True, "NowPlayingItem": item, "PlayState": {
                "PositionTicks": self.at * 10_000, "AudioStreamIndex": 2, "SubtitleStreamIndex": self.subtitle, "MediaSourceId": "m1"}}
            return httpx.Response(200, json=[tv, {"Id": "s2", "DeviceName": "Idle phone"}] if self.on else [])
        if path == "/Items":
            return httpx.Response(200, json={"Items": [{"Id": "i1", "MediaStreams": self.streams()}]})
        if path == "/Library/VirtualFolders":
            return httpx.Response(200, json=[])
        if path.endswith("/Message"):
            self.said.append(json.loads(req.content)["Text"])
        if path.endswith("/Playing"):
            self.started.append(q)
            if self.obeys:
                self.subtitle = int(q["SubtitleStreamIndex"])
        return httpx.Response(204)


async def _jelly(services, world, video, **kw):
    jf = Jelly(world, services, video, **kw)
    await services.store.update({"jellyfin_url": "http://jelly.test", "jellyfin_api_key": "k-123456789", "watch_reload": True})
    services.watch.pause = 0.01
    return jf


class Emby(Jelly):
    """The same television, asked the way Emby's documentation says."""

    def answer(self, req: httpx.Request) -> httpx.Response:
        path, q = req.url.path, dict(req.url.params)
        assert path.startswith("/emby/") and req.headers["X-Emby-Token"] == "k-123456789"
        path = path.removeprefix("/emby")
        if path == "/Library/VirtualFolders/Query":
            return httpx.Response(200, json={"Items": []})
        if path.endswith("/Message"):
            assert not req.content and q["Header"] and q["TimeoutMs"]
            self.said.append(q["Text"])
            return httpx.Response(204)
        if path.endswith("/Playing"):
            assert set(q) == {"PlayCommand", "ItemIds", "StartPositionTicks"}
            self.started.append({**q, **json.loads(req.content)})
            if self.obeys:
                self.subtitle = self.started[-1]["SubtitleStreamIndex"]
            return httpx.Response(204)
        return super().answer(httpx.Request(req.method, f"http://x{path}", params=q))


async def _wait(check, tries=2000):
    for _ in range(tries):
        if check():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("it did not happen")


async def test_the_television_loads_it_by_itself_and_the_rest_before_it_runs_out(services, world, client):
    video, m = await _film(services, world)
    jf = await _jelly(services, world, video, at=3 * MIN)
    rid = (await client.post("/api/watch", json={"movie_id": m.id})).json()["id"]
    await _done(services, rid)
    await _wait(lambda: jf.started)
    q = jf.started[0]
    assert q["PlayCommand"] == "PlayNow" and q["ItemIds"] == "i1" and q["StartPositionTicks"] == str(3 * MIN * 10_000)
    assert q["SubtitleStreamIndex"] == "3" and q["AudioStreamIndex"] == "2" and q["MediaSourceId"] == "m1"
    assert not jf.said
    await asyncio.sleep(0.4)
    assert len(jf.started) == 1  # the film isn't interrupted again while the loaded part lasts
    jf.at = 99 * MIN
    await _wait(lambda: len(jf.started) == 2)
    await _wait(lambda: not services.watch._following)


async def test_a_television_that_ignores_it_gets_a_message(services, world, client):
    video, m = await _film(services, world)
    jf = await _jelly(services, world, video, obeys=False)
    await _done(services, (await client.post("/api/watch", json={"movie_id": m.id})).json()["id"])
    await _wait(lambda: jf.said)
    assert "Stop and resume" in jf.said[0]
    jf.on = False
    await _wait(lambda: not services.watch._following)  # stopped: nobody to follow


async def test_emby_loads_it_too_and_gets_the_message(services, world, client):
    video, m = await _film(services, world)
    emby = Emby(world, services, video, at=3 * MIN)
    await services.store.update({"emby_url": "http://jelly.test", "emby_api_key": "k-123456789", "watch_reload": True})
    services.watch.pause = 0.01
    assert [p["server"] for p in (await client.get("/api/watch/playing")).json()] == ["Emby"]
    await _done(services, (await client.post("/api/watch", json={"movie_id": m.id})).json()["id"])
    await _wait(lambda: emby.started)
    assert emby.started[0] == {"PlayCommand": "PlayNow", "ItemIds": "i1", "StartPositionTicks": str(3 * MIN * 10_000),
                               "SubtitleStreamIndex": 3, "AudioStreamIndex": 2, "MediaSourceId": "m1"}
    assert not emby.said
    emby.obeys, emby.subtitle, emby.at = False, None, 99 * MIN
    await _wait(lambda: emby.said)
    assert "Hebrew is ready. Stop and resume" in emby.said[0]
    await _wait(lambda: not services.watch._following)


async def test_trying_it_changes_no_file(services, world, client):
    he = "".join(f"{i}\n{_ts(i)} --> {_ts(i + 1)}\nשלום לכולם, מה שלומכם היום?\n\n" for i in range(1, 9))
    video, m = await _film(services, world, {"en": FILM, "he": he})
    assert (await client.post("/api/watch/try", json={"session": "s1"})).status_code == 409  # no Jellyfin yet
    jf = await _jelly(services, world, video, at=7 * MIN)
    on = (await client.get("/api/watch/playing")).json()
    assert on == [{"server": "Jellyfin", "session": "s1", "device": "Living room", "title": "Alpha (2020)", "href": f"/movie/{m.id}",
                   "app": "", "at": "7:00", "can_reload": True, "why": None}]
    assert (await client.post("/api/watch/try", json={"session": "s1"})).json() == {"worked": True}
    jf.obeys, jf.subtitle = False, None
    assert (await client.post("/api/watch/try", json={"session": "s1"})).json() == {"worked": False}
    video.with_name("Alpha.he.srt").unlink()
    r = await client.post("/api/watch/try", json={"session": "s1"})
    assert r.status_code == 409 and "already has a Hebrew subtitle" in r.json()["detail"]
    jf.refused = True
    assert (await client.get("/api/watch/playing")).json() == []
    assert "did not accept" in (await client.post("/api/watch/try", json={"session": "s1"})).json()["detail"]


async def test_what_is_on_starts_by_itself_but_not_a_misclick(services, world):
    video, m = await _film(services, world)
    jf = await _jelly(services, world, video, at=2 * MIN)
    await services.store.update({"watch_mode": "auto", "watch_reload": False})
    assert await services.watch.look() == 0  # seen for the first time
    assert await services.watch.look() == 1
    assert await services.watch.look() == 0  # already on its way
    async with services.sessionmaker() as s:
        req = (await s.execute(select(TranslationRequest))).scalar_one()
    assert req.trigger == "watch" and (await _done(services, req.id)).status == "completed"
    assert jf.said


@pytest.mark.parametrize("why", ["nearly over", "excluded", "paused", "limit", "budget"])
async def test_what_is_on_is_left_alone_when_it_should_be(services, world, why):
    video, m = await _film(services, world)
    await _jelly(services, world, video, at=97 * MIN if why == "nearly over" else 0)
    await services.store.update({"watch_mode": "auto"})
    if why == "excluded":
        async with services.sessionmaker() as s:
            (await s.get(Movie, m.id)).include = False
            await s.commit()
    if why == "paused":
        await services.store.update({"queue_paused": True})
    if why == "limit":
        await services.store.update({"watch_per_day": 1})
        async with services.sessionmaker() as s:
            s.add(TranslationRequest(media_type="file", title="x", source_path="x", target_lang="he", output_path="x", trigger="watch", status="completed"))
            await s.commit()
    if why == "budget":
        async def no(trigger):
            return trigger != "watch"
        services.automation.allowed = no
    assert [await services.watch.look() for _ in range(3)] == [0, 0, 0]
    async with services.sessionmaker() as s:
        assert not (await s.execute(select(TranslationLine))).scalars().all()


async def test_plex_reports_what_is_on(world):
    world.extra["plex.on"] = lambda req: httpx.Response(200, json={"MediaContainer": {"Metadata": [
        {"type": "episode", "ratingKey": "77", "viewOffset": 61000, "duration": 2_400_000, "Session": {"id": "abc"},
         "Player": {"title": "Bedroom TV", "state": "paused"}, "Media": [{"Part": [{"file": "/data/tv/S/S.S01E02.mkv"}]}]},
        {"type": "track", "Media": [{"Part": [{"file": "/music/a.flac"}]}]}]}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(world.handler)) as http:
        got = await ms.plex_playing(ms.PlexClient("http://plex.on", "t-12345678", client=http))
    assert got == [ms.Playing("Plex", "abc", "episode", "/data/tv/S/S.S01E02.mkv", "77", 61000, 2_400_000, "Bedroom TV", True, True)]


async def test_a_message_when_the_first_part_is_ready(services, world, client):
    _, m = await _film(services, world)
    await services.store.update({"notify_discord_webhook": "https://discord.com/api/webhooks/1/abc"})
    await _done(services, (await client.post("/api/watch", json={"movie_id": m.id})).json()["id"])
    await services.notifier.drain()
    bodies = [b for _, _, b in world.sent]
    assert any("is ready for the first" in b for b in bodies) and any("subtitle is ready" in b for b in bodies)


async def _most_at_once(services, world, client, vendor, monkeypatch, **settings):
    _, m = await _film(services, world, watch_at_once=6, **settings)
    async with services.sessionmaker() as s:
        (await s.execute(select(Service))).scalar_one().provider = vendor
        await s.commit()
    now, most, post = 0, 0, httpx.AsyncClient.post

    async def slow(self, url, **kw):
        nonlocal now, most
        now += 1
        most = max(most, now)
        await asyncio.sleep(0.05)
        now -= 1
        return await post(self, url, **kw)
    monkeypatch.setattr(httpx.AsyncClient, "post", slow)
    rid = (await services.watch.start(m.id))["id"]
    assert (await _done(services, rid)).status == "completed"
    waiting, most = most, 0
    await services.translator.reset_for_retry(rid)  # translate again, the ordinary way
    services.translator.run_first(rid)
    assert (await _done(services, rid)).status == "completed"
    return waiting, most


@pytest.mark.parametrize("vendor,waiting", [("openai", 6), ("openai_compat", 2)])
async def test_more_requests_at_once_while_someone_waits(services, world, client, monkeypatch, vendor, waiting):
    """An own server keeps its number, and an ordinary translation is as calm as before."""
    assert await _most_at_once(services, world, client, vendor, monkeypatch) == (waiting, 2)


async def test_requests_a_minute_count_together():
    from app.services.router import AdapterRegistry, ProviderConfig
    cfg, reg = ProviderConfig(1, "x", "openai", "m", rpm_limit=50), AdapterRegistry()
    calm, quick = reg.get(cfg), reg.get(cfg.in_a_hurry(8))
    assert calm is not quick and calm.limiter is quick.limiter and quick.cfg.max_concurrency == 8
    assert reg.get(cfg) is calm and reg.get(cfg.in_a_hurry(8)) is quick
    assert cfg.in_a_hurry(2) is cfg  # never fewer than usual
    await reg.aclose()


async def test_a_quick_look_leaves_out_what_it_knows(services, world):
    video, _ = await _film(services, world)
    await _jelly(services, world, video, at=99 * MIN)  # nearly over
    await services.store.update({"watch_mode": "auto"})
    asked, real = [], services.watch._begin

    async def begin(owner, on):
        asked.append(owner.id)
        return await real(owner, on)
    services.watch._begin = begin
    assert [await services.watch.look(only_new=True) for _ in range(4)] == [0] * 4 and len(asked) == 1
    await services.watch.look()
    assert len(asked) == 2


async def test_a_paused_queue_is_named(services, world, client):
    video, _ = await _film(services, world)
    await _jelly(services, world, video)
    await services.store.update({"watch_mode": "auto", "queue_paused": True})
    assert "queue is paused" in (await client.get("/api/watch/playing")).json()[0]["why"]
