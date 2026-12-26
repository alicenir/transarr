"""Watching next first: Plex On Deck, Jellyfin Next Up and Overseerr requests go to the front of automation."""
import httpx
from sqlalchemy import select

from app.connectors.mediaserver import Upcoming
from app.models import Episode, Movie, Show, TranslationRequest
from app.services.watching import WatchingNext, match

from .conftest import SRT_EN, make_video


def _m(i, path, tmdb=None):
    return Movie(id=i, title=f"M{i}", file_path=path, tmdb_id=tmdb)


def _e(i, show, season, number):
    return Episode(id=i, show_id=show, season_number=season, episode_number=number, file_path=f"/tv/S/S.S{season:02}E{number:02}.mkv")


def test_match_by_file_name_ids_and_the_next_episodes():
    movies = [_m(1, "/media/a/A.mkv", 11), _m(2, "/media/b/B.mkv", 22)]
    shows = [Show(id=9, title="S", tvdb_id=99)]
    eps = [_e(10 + n, 9, 1, n) for n in range(1, 6)] + [_e(20, 9, 0, 1)]
    up = [
        Upcoming("episode", "D:\\Plex\\S\\S.S01E02.mkv", source="Plex On Deck"),  # another path for the same file
        Upcoming("movie", "/data/B.mkv", source="Jellyfin Next Up"),
        Upcoming("movie", tmdb=11, source="Requested"),
        Upcoming("episode", "/nowhere/Unknown.mkv"),
    ]
    p = match(up, movies, shows, eps, ahead=2)
    assert [m.id for m in p.movies] == [2, 1]
    assert [e.id for e in p.episodes] == [12, 13]
    assert p.why["episode:12"] == "Plex On Deck" and p.why["movie:1"] == "Requested"
    asked = match([Upcoming("show", tvdb=99, seasons=(1,), source="Requested")], movies, shows, eps, ahead=1)
    assert [e.id for e in asked.episodes] == [11, 12, 13]  # the start of the season, specials left out


def _servers(on_deck: str, requested_tmdb: int):
    def handle(req: httpx.Request) -> httpx.Response:
        host, path = req.url.host, req.url.path
        if host == "plex.test" and path == "/library/onDeck":
            assert req.headers["X-Plex-Token"] == "plex-token-1"
            return httpx.Response(200, json={"MediaContainer": {"Metadata": [
                {"type": "movie", "Media": [{"Part": [{"file": on_deck}]}]}]}})
        if host == "jelly.test" and path == "/Users":
            return httpx.Response(200, json=[{"Id": "u1"}])
        if host == "jelly.test":
            return httpx.Response(200, json={"Items": []})
        if host == "emby.test" and path == "/emby/Users/Query":
            return httpx.Response(200, json={"Items": [{"Id": "e1"}], "TotalRecordCount": 1})
        if host == "emby.test" and path in ("/emby/Shows/NextUp", "/emby/Users/e1/Items/Resume"):
            assert req.headers["X-Emby-Token"] == "emby-key-1"
            return httpx.Response(200, json={"Items": [{"Type": "Movie", "Path": "/emby-films/B.mkv"}] if path.endswith("Resume") else []})
        if host == "seerr.test" and path == "/api/v1/request":
            return httpx.Response(200, json={"results": [
                {"createdAt": "2099-01-01T00:00:00Z", "status": 2, "media": {"mediaType": "movie", "tmdbId": requested_tmdb}},
                {"createdAt": "2000-01-01T00:00:00Z", "status": 2, "media": {"mediaType": "movie", "tmdbId": 1}},
            ]})
        return httpx.Response(404)
    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


async def test_automation_takes_them_first(services, world, client):
    md = services.media / "movies"
    for i, name in enumerate("ABCD", start=1):
        make_video(md / name, name, {"en": SRT_EN})
        world.add_movie(i, name, f"/movies/{name}/{name}.mkv")
        world.movies[-1]["tmdbId"] = 100 + i
    await services.library.sync_movies()
    await services.store.update({
        "movie_delay_hours": 0, "next_enabled": True,
        "plex_url": "http://plex.test", "plex_api_key": "plex-token-1",
        "jellyfin_url": "http://jelly.test", "jellyfin_api_key": "jelly-key-1",
        "overseerr_url": "http://seerr.test", "overseerr_api_key": "seerr-key-1",
    })
    http = _servers("/plexmedia/movies/C/C.mkv", 104)
    services.automation.first = WatchingNext(services.sessionmaker, services.store, http).pick
    summary = await services.automation.run(budget=2)
    assert summary.queued == 2
    async with services.sessionmaker() as s:
        queued = [r.movie_id for r in (await s.execute(select(TranslationRequest).order_by(TranslationRequest.id))).scalars()]
        titles = {m.id: m.title for m in (await s.execute(select(Movie))).scalars()}
    assert [titles[i] for i in queued] == ["C", "D"]  # on deck, then requested; A and B wait for the rotation
    shown = (await client.get("/api/watching")).json()
    assert [(t["title"], t["why"]) for t in shown["titles"]] == [("C (2020)", "Plex On Deck"), ("D (2020)", "Requested")]
    await http.aclose()


async def test_off_by_default_and_a_server_down_is_not_fatal(services, world):
    make_video(services.media / "movies" / "A", "A", {"en": SRT_EN})
    world.add_movie(1, "A", "/movies/A/A.mkv")
    await services.library.sync_movies()
    await services.store.update({"movie_delay_hours": 0, "plex_url": "http://plex.test", "plex_api_key": "plex-token-1"})
    calls = []

    def down(req):
        calls.append(req.url.host)
        return httpx.Response(500)
    http = httpx.AsyncClient(transport=httpx.MockTransport(down))
    services.automation.first = WatchingNext(services.sessionmaker, services.store, http).pick
    assert (await services.automation.run(budget=5)).queued == 1 and calls == []
    await services.store.update({"next_enabled": True})
    async with services.sessionmaker() as s:
        await s.execute(TranslationRequest.__table__.delete())
        await s.commit()
    assert (await services.automation.run(budget=5)).queued == 1 and calls
    await http.aclose()


async def test_emby_says_what_is_next_too(services):
    await services.store.update({"emby_url": "http://emby.test/emby/", "emby_api_key": "emby-key-1"})
    http = _servers("", 0)
    watching = WatchingNext(services.sessionmaker, services.store, http)
    assert await watching._gather() == [Upcoming("movie", "/emby-films/B.mkv", source="Emby Next Up")]
    await services.store.update({"next_emby": False})
    assert await watching._gather() == []
    await http.aclose()
