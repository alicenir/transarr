"""Watch now without opening TransArr: Plex stops with a message, and the next episode is ready before play is pressed."""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from app.models import LogEntry, TranslationRequest

from .conftest import make_video
from .test_watchnow import FILM, MIN, _done, _film, _notes, _ts, _wait


class Plex:
    """A Plex with one television. Whoever sits there presses play again after the video was stopped (``patient``)."""

    def __init__(self, world, video, at=0, kind="movie", allowed=True, user=1, forgets=False):
        self.video, self.at, self.kind, self.allowed = video, at, kind, allowed
        self.said, self.chosen, self.n, self.on, self.sees = [], [], 1, True, True
        self.user, self.forgets, self.place, self.placed = user, forgets, 0 if forgets else at, []
        self.quiet, self.deaf, self.app = 0, False, "Plex for Apple TV"  # deaf: like Infuse, it plays on whatever Plex says
        world.extra["plex.tv"] = self.answer

    def answer(self, req: httpx.Request) -> httpx.Response:
        path, q = req.url.path, dict(req.url.params)
        if path == "/status/sessions":
            quiet, self.quiet = self.quiet, max(0, self.quiet - 1)
            return httpx.Response(200, json={"MediaContainer": {"Metadata": [
                {"type": self.kind, "ratingKey": "7", "viewOffset": self.at, "duration": 100 * MIN, "Session": {"id": f"p{self.n}"}, "User": {"id": str(self.user)},
                 "Player": {"title": "Living room", "product": self.app, "state": "playing"}, "Media": [{"Part": [{"file": f"/data/{self.video.name}"}]}]}] if self.on and not quiet else []}})
        if path == "/status/sessions/terminate":
            if not self.allowed:
                return httpx.Response(403)
            assert q["sessionId"] == f"p{self.n}"
            self.said.append((self.at, q["reason"]))
            self.n += 1  # resumed: a new session at the same place
            self.quiet = 0 if self.deaf else 1
            if self.forgets:
                self.on, self.place = False, 0
            return httpx.Response(200)
        if path == "/:/progress":
            assert q["key"] == "7" and q["identifier"] == "com.plexapp.plugins.library" and q["state"] == "stopped"
            self.place = int(q["time"])
            self.placed.append(self.place)
        if path == "/library/metadata/7":
            heb = self.sees and list(self.video.parent.glob(f"{self.video.stem}.he*.srt"))
            streams = [{"id": 1, "streamType": 2}, {"id": 2, "streamType": 3, "languageTag": "he"}, *([{"id": 9, "streamType": 3, "key": "/library/streams/9", "languageTag": "he", "languageCode": "heb"}] if heb else [])]
            return httpx.Response(200, json={"MediaContainer": {"Metadata": [{"viewOffset": self.place, "Media": [{"Part": [{"id": 5, "file": f"/data/{self.video.name}", "Stream": streams}]}]}]}})
        if path.startswith("/library/parts/"):
            self.chosen.append((path, q["subtitleStreamID"]))
        if path == "/library/sections":
            return httpx.Response(200, json={"MediaContainer": {"Directory": []}})
        return httpx.Response(200)


async def _plex(services, world, video, **kw):
    px = Plex(world, video, **kw)
    await services.store.update({"plex_url": "http://plex.tv", "plex_api_key": "t-123456789", "watch_stop": True})
    services.watch.pause = 0.01
    return px


async def test_plex_stops_with_a_message_and_again_before_the_part_runs_out(services, world, client):
    video, m = await _film(services, world)
    px = await _plex(services, world, video, at=3 * MIN)
    await _done(services, (await client.post("/api/watch", json={"movie_id": m.id})).json()["id"])
    await _wait(lambda: px.said)
    assert px.said == [(3 * MIN, "Not an error: the Hebrew subtitle is ready. Press play to continue from 3:00.")]
    assert px.chosen == [("/library/parts/5", "9")]  # the separate file, not the one inside the video
    await asyncio.sleep(0.4)
    assert len(px.said) == 1  # the loaded part lasts, or play loaded all of it
    px.at = 99 * MIN
    await _wait(lambda: not services.watch._following)
    assert len(px.said) <= 2


async def test_plex_is_left_alone_when_switched_off_or_before_it_sees_the_file(services, world, client):
    video, m = await _film(services, world)
    px = await _plex(services, world, video)
    px.sees = False
    await _done(services, (await client.post("/api/watch", json={"movie_id": m.id})).json()["id"])
    await asyncio.sleep(0.5)
    assert not px.said
    await services.watch.stop()
    video2, b = await _film(services, world, name="Beta", watch_stop=False)
    px = Plex(world, video2)
    await _done(services, (await client.post("/api/watch", json={"movie_id": b.id})).json()["id"])
    await asyncio.sleep(0.3)
    assert not px.said and not px.chosen


async def test_a_video_started_after_the_first_part_is_not_stopped_at_once(services, world, client):
    video, m = await _film(services, world)
    px = await _plex(services, world, video)
    px.on = False
    seen = []
    real = services.translator._save_ahead

    async def slow(session, req, lines):
        await real(session, req, lines)
        if services.watch._following and not seen:
            seen.append(1)
            px.on = True  # they start it now, with the first part loaded
            await asyncio.sleep(0.5)
    services.translator._save_ahead = slow
    await _done(services, (await client.post("/api/watch", json={"movie_id": m.id})).json()["id"])
    await asyncio.sleep(0.3)
    assert seen and not px.said
    px.at = 60 * MIN
    await _wait(lambda: px.said)
    assert px.said == [(60 * MIN, "Not an error: the rest of the Hebrew subtitle is ready. Press play to continue from 1:00:00.")]
    await _wait(lambda: not services.watch._following)


async def test_trying_it_on_plex(services, world, client):
    video, m = await _film(services, world)
    px = await _plex(services, world, video)
    assert (await client.get("/api/watch/playing")).json()[0]["can_reload"] is True
    assert (await client.post("/api/watch/try", json={"session": "p1"})).json() == {"worked": True}
    assert "test" in px.said[0][1]
    px.allowed = False
    r = await client.post("/api/watch/try", json={"session": "p2"})
    assert r.status_code == 409 and "Plex Pass" in r.json()["detail"]


async def _show(services, world, episodes, **settings):
    videos = {}
    folder = services.media / "tv" / "Serial"
    for season, number, he in episodes:
        name = f"Serial.S{season:02}E{number:02}"
        videos[(season, number)] = make_video(folder / f"Season {season}", name, {"en": FILM, **({"he": HE} if he else {})})
    world.add_series(1, "Serial", "/tv/Serial", [(s, n, f"/tv/Serial/Season {s}/Serial.S{s:02}E{n:02}.mkv") for s, n, _ in episodes])
    await services.library.sync_shows()
    await services.store.update({"check_timing": False, "watch_next": True, **settings})
    return videos


HE = "".join(f"{i}\n{_ts(i)} --> {_ts(i + 1)}\nשלום לכולם, מה שלומכם היום?\n\n" for i in range(1, 9))


async def _queued(services):
    async with services.sessionmaker() as s:
        rows = (await s.execute(select(TranslationRequest).order_by(TranslationRequest.id))).scalars().all()
    return [(r.source_path[-13:-7], r.trigger, "watch" in json.loads(r.options_json or "{}"), r.queue_order) for r in rows]


async def test_the_next_episode_is_translated_while_this_one_is_on(services, world):
    videos = await _show(services, world, [(0, 1, False), (1, 1, True), (1, 2, True), (2, 1, False), (2, 2, False)], batch_api="everything")
    px = await _plex(services, world, videos[(1, 2)], kind="episode", at=99 * MIN)  # nearly over is no reason to skip the next
    assert [await services.watch.look() for _ in range(3)] == [0, 1, 0]
    assert await _queued(services) == [("S02E01", "watch", False, -1)]  # a whole one, into the next season, never the special
    # it is on before it was translated: from now on the parts come early
    await services.store.update({"watch_mode": "auto"})
    px.video, px.at, px.n = videos[(2, 1)], 0, 50
    run, held = services.translator.run_first, []
    services.translator.run_first = held.append  # a quick computer would be done, and the mark gone, before we look
    assert [await services.watch.look() for _ in range(2)] == [0, 1]
    q = await _queued(services)
    assert q[0][2] and [x[0] for x in q] == ["S02E01", "S02E02"] and held == [1]
    run(1)
    assert (await _done(services, 1)).status == "completed"
    await _wait(lambda: px.said)


async def test_next_episodes_know_their_limits(services, world):
    videos = await _show(services, world, [(1, n, n == 1) for n in range(1, 6)], watch_next_count=3, watch_per_day=2)
    px = await _plex(services, world, videos[(1, 1)], kind="episode")
    assert [await services.watch.look() for _ in range(2)] == [0, 2]  # three wanted, two a day
    await services.store.update({"watch_per_day": 20})
    async with services.sessionmaker() as s:
        for r in (await s.execute(select(TranslationRequest))).scalars():
            r.status, r.completed_at = "cancelled", r.created_at
        await s.commit()
    px.n = 9
    assert [await services.watch.look() for _ in range(2)] == [1, 0]  # what a person stopped is not started again
    assert [x[0] for x in await _queued(services)] == ["S01E02", "S01E03", "S01E04"]


async def test_watching_starts_while_it_is_being_translated(services, world, client):
    """The translation runs already in the usual order: the parts are saved from the moment someone wants to watch."""
    _, m = await _film(services, world)
    seen, real, asked = _notes(services), services.translator._save_ahead, []

    async def ask(session, req, lines):
        if not asked:
            asked.append(1)
            r = await client.post("/api/watch", json={"movie_id": m.id})
            assert r.status_code == 200 and r.json()["id"] == req.id
        await real(session, req, lines)
    services.translator._save_ahead = ask
    await services.automation.queue_movie(m.id, "manual", respect_rules=False)
    services.translator.run_first(1)
    assert (await _done(services, 1)).status == "completed"
    assert seen[0].first and not seen[0].whole and seen[-1].whole


async def _why(client):
    return (await client.get("/api/watch/playing")).json()[0]["why"]


async def test_a_subtitle_deleted_outside_the_app_counts_as_missing(services, world, client):
    video, m = await _film(services, world, {"en": FILM, "he": HE}, watch_mode="auto")
    px = await _plex(services, world, video)
    assert "about to look" in await _why(client)
    assert [await services.watch.look() for _ in range(2)] == [0, 0]
    assert await _why(client) == "It already has its subtitle."
    video.with_name("Alpha.he.srt").unlink()  # while it is on, by hand, no sync since
    assert await services.watch.look() == 1
    assert await _why(client) in ("Its translation is on its way.", "Its translation started.")
    await _done(services, 1)
    video.with_name("Alpha.he.srt").unlink(missing_ok=True)
    px.n = 1  # still the same viewing
    assert await services.watch.look() == 0  # once for each viewing, whatever happens to the file
    await _wait(lambda: px.said)


async def test_the_reason_is_shown_and_in_the_log_once(services, world, client):
    video, m = await _film(services, world, watch_mode="auto")
    await _plex(services, world, video)
    async with services.sessionmaker() as s:
        s.add(TranslationRequest(media_type="movie", movie_id=m.id, title="x", source_path="x", target_lang="he", output_path="x",
                                 trigger="manual", status="failed", completed_at=datetime.now(timezone.utc)))
        await s.commit()
    assert [await services.watch.look() for _ in range(4)] == [0, 0, 0, 0]
    assert "last translation failed" in await _why(client)
    async with services.sessionmaker() as s:
        rows = [e for e in (await s.execute(select(LogEntry))).scalars() if "did not start" in e.title]
    assert len(rows) == 1 and "Alpha" in rows[0].title


async def test_plex_leaves_the_file_out_while_it_converts(world):
    from app.connectors import mediaserver as ms
    def answer(req):
        if req.url.path == "/status/sessions":
            return httpx.Response(200, json={"MediaContainer": {"Metadata": [{"type": "movie", "ratingKey": "7", "Session": {"id": "a"},
                                                                              "Media": [{"Part": [{"id": "6", "decision": "transcode"}]}]}]}})
        return httpx.Response(200, json={"MediaContainer": {"Metadata": [{"Media": [{"Part": [{"id": 5, "file": "/x/HD.mkv"}]}, {"Part": [{"id": 6, "file": "/x/4K.mkv"}]}]}]}})
    world.extra["plex.on"] = answer
    async with httpx.AsyncClient(transport=httpx.MockTransport(world.handler)) as http:
        (p,) = await ms.plex_playing(ms.PlexClient("http://plex.on", "t-12345678", client=http))
    assert p.file == "/x/4K.mkv"


@pytest.mark.parametrize("user", [1, 23])
async def test_play_goes_on_from_the_same_place(services, world, client, user):
    video, m = await _film(services, world, {"en": FILM, "he": HE})
    px = await _plex(services, world, video, at=3 * MIN, user=user, forgets=True)
    (now,) = (await client.get("/api/watch/playing")).json()
    assert await services.watch.try_reload(now["session"])
    assert len(px.said) == 1
    if user == 1:
        assert px.place == 3 * MIN  # Plex lost it when the video stopped, and got it back
    else:
        assert not px.placed  # another person's place never lands in the owner's account


async def test_a_place_plex_kept_is_left_alone(services, world, client):
    video, m = await _film(services, world, {"en": FILM, "he": HE})
    px = await _plex(services, world, video, at=3 * MIN)
    px.place = 3 * MIN - 9000
    assert await services.watch.try_reload("p1")
    assert not px.placed


async def _titles(services):
    async with services.sessionmaker() as s:
        return [(e.title, e.hint or "") for e in (await s.execute(select(LogEntry))).scalars()]


async def test_the_place_is_kept_until_play_is_pressed(services, world, client):
    """The message can stay on the television for a while. Closing it makes the player report the beginning."""
    video, m = await _film(services, world, {"en": FILM, "he": HE})
    px = await _plex(services, world, video, at=3 * MIN, forgets=True)
    assert await services.watch.try_reload("p1")
    assert "continue from 3:00" in px.said[0][1]
    px.place = 0  # they close the message only now
    await _wait(lambda: px.place == 3 * MIN)
    px.on = True
    await _wait(lambda: not services.watch._holding)
    px.place = 0
    await asyncio.sleep(0.1)
    assert px.place == 0  # it is on again: the place is the player's own business
    assert not [t for t, _ in await _titles(services) if "instead of" in t]


async def test_starting_from_the_beginning_anyway_is_in_the_log(services, world, client):
    video, m = await _film(services, world, {"en": FILM, "he": HE})
    px = await _plex(services, world, video, at=3 * MIN, forgets=True, user=23)
    assert await services.watch.try_reload("p1")
    px.at, px.on = 0, True
    await _wait(lambda: not services.watch._holding)
    (said,) = [(t, h) for t, h in await _titles(services) if "instead of" in t]
    assert said[0] == "Living room started again at 0:00 instead of 3:00" and "Skip to 3:00" in said[1] and "Someone else" in said[1]


async def test_a_player_that_does_not_stop_is_told_apart(services, world, client):
    video, m = await _film(services, world)
    px = await _plex(services, world, video, at=3 * MIN)
    px.deaf, px.app = True, "Infuse"
    await _done(services, (await client.post("/api/watch", json={"movie_id": m.id})).json()["id"])
    await _wait(lambda: services.watch._deaf)
    while not any("went on playing" in t for t, _ in await _titles(services)):  # written down right after
        await asyncio.sleep(0.02)
    (said,) = [(t, h) for t, h in await _titles(services) if "went on playing" in t]
    assert "Hebrew subtitle is ready, but Living room" in said[0] and said[1].startswith("Infuse doesn't stop")
    assert (await client.get("/api/watch/playing")).json()[0]["app"] == "Infuse"
    px.at = 99 * MIN
    await asyncio.sleep(0.4)
    assert len(px.said) == 1  # asked once, not again and again
    assert (await client.post("/api/watch/try", json={"session": f"p{px.n}"})).json() == {"worked": False}


async def test_a_player_that_is_not_in_every_list_is_seen(services, world, client):
    """Infuse comes and goes in what Plex says is on, each time as another session."""
    video, m = await _film(services, world, watch_mode="auto")
    px = await _plex(services, world, video)
    assert await services.watch.look() == 0
    px.on = False
    assert await services.watch.look() == 0
    px.on, px.n = True, 8
    assert await services.watch.look() == 1
    services.watch._seen = {k: t - 600 for k, t in services.watch._seen.items()}
    px.n = 9
    assert await services.watch.look() == 0  # long ago says nothing about now


def test_what_counts_as_nearly_over():
    from app.services.watchnow import nearly_over
    assert nearly_over(96 * MIN, 100 * MIN) and not nearly_over(94 * MIN, 100 * MIN)
    assert not nearly_over(0, 4 * MIN) and nearly_over(3 * MIN, 4 * MIN)  # something short, from the beginning
    assert not nearly_over(15_000, 0) and not nearly_over(15_000, 16_000)  # a length that can't be true
    assert not nearly_over(100 * MIN, 50 * MIN)  # a place that can't be true


async def test_a_wrong_place_at_the_start_does_not_stick(services, world, client):
    await _film(services, world, watch_mode="auto")
    video = services.media / "movies" / "Alpha (2020)" / "Alpha.mkv"
    px = await _plex(services, world, video, at=99 * MIN)
    assert [await services.watch.look() for _ in range(2)] == [0, 0]
    assert await _why(client) == "It's in its last five minutes."
    px.at = 15_000
    assert "about to look" in await _why(client)
    assert await services.watch.look() == 1


@pytest.mark.parametrize("wanted", [True, False])
async def test_the_phone_hears_that_the_limit_stopped_it(services, world, client, wanted):
    video, m = await _film(services, world, watch_mode="auto", watch_per_day=1, notify_discord_webhook="https://discord.com/api/webhooks/1/abc",
                           notify_watch_limit=wanted)
    px = await _plex(services, world, video)
    async with services.sessionmaker() as s:
        s.add(TranslationRequest(media_type="file", title="x", source_path="x", target_lang="he", output_path="x", trigger="watch", status="completed"))
        await s.commit()
    for n in range(4):
        px.n = n  # another session each time, as Infuse does
        assert await services.watch.look() == 0
    await services.notifier.drain()
    said = [b for _, _, b in world.sent if "did not start" in b]
    assert len(said) == (1 if wanted else 0) and all("Alpha" in b and "limit of 1 a day" in b for b in said)


@pytest.mark.parametrize("before,after,starts", [("cancelled", "completed", 1), ("failed", "completed", 1), ("completed", "cancelled", 0)])
async def test_only_the_last_try_counts(services, world, client, before, after, starts):
    """Stopped once, translated after that and the file deleted: nothing is in the way of a new one."""
    video, m = await _film(services, world, watch_mode="auto")
    await _plex(services, world, video)
    now = datetime.now(timezone.utc)
    async with services.sessionmaker() as s:
        for status, ago in ((before, 5), (after, 2)):
            s.add(TranslationRequest(media_type="movie", movie_id=m.id, title="x", source_path="x", target_lang="he", output_path="x",
                                     trigger="manual", status=status, completed_at=now - timedelta(hours=ago)))
        await s.commit()
    assert [await services.watch.look() for _ in range(2)] == [0, starts]
    if not starts:
        assert "was stopped" in await _why(client)
