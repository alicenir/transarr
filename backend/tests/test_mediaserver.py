"""Plex and Jellyfin are told about a new subtitle, in the folder they know the title by."""
import httpx

from app.connectors.mediaserver import Library, folders_to_scan, tail_of

from .test_translator import _movie, _sync_alpha

MOVIES = Library("1", "Movies", "movies", ("/data/movies",))
SHOWS = Library("2", "TV", "shows", ("/data/tv", "/mnt/more/tv"))
MUSIC = Library("3", "Music", "other", ("/data/music",))


def test_the_folder_as_someone_already_sees_it_wins():
    assert folders_to_scan([MOVIES, SHOWS], "movies", ["/media/movies/Alpha (2020)", "/data/movies/Alpha (2020)"], "Alpha (2020)") == \
        [(MOVIES, "/data/movies/Alpha (2020)")]


def test_otherwise_the_title_folder_under_each_fitting_library():
    assert folders_to_scan([MOVIES, SHOWS, MUSIC], "shows", ["/media/tv/Show/Season 01"], "Show/Season 01") == \
        [(SHOWS, "/data/tv/Show/Season 01"), (SHOWS, "/mnt/more/tv/Show/Season 01")]


def test_windows_folders_ignore_case():
    lib = Library("1", "Movies", "movies", ("D:\\Movies",))
    assert folders_to_scan([lib], "movies", ["d:/movies/Alpha"], "Alpha") == [(lib, "d:/movies/Alpha")]


def test_the_title_part_of_a_folder():
    assert tail_of("/media/tv/The Show/Season 01", "/tv/The Show", 2) == "The Show/Season 01"
    assert tail_of("/media/tv/The Show/Season 01", None, 2) == "The Show/Season 01"
    assert tail_of("/media/tv/The Show", "/tv/The Show", 2) == "The Show"  # episodes straight in the show folder
    assert tail_of("/media/movies/Alpha (2020)", None, 1) == "Alpha (2020)"


async def test_every_server_hears_about_a_written_subtitle(services, world, sessionmaker_):
    await services.store.update({"plex_url": "http://plex.test:32400", "plex_api_key": "plex-token",
                                 "jellyfin_url": "http://jf.test:8096", "jellyfin_api_key": "jf-key",
                                 "emby_url": "http://emby.test:8096/emby", "emby_api_key": "emby-key"})
    await _sync_alpha(services, world)
    movie = await _movie(sessionmaker_)
    await services.library.notify_written(movie.id, None)
    folder = movie.remote_path.rsplit("/", 1)[0]  # e.g. /movies/Alpha: Jellyfin sees what Radarr sees
    name = folder.rsplit("/", 1)[1]
    assert ("plex.test", "/library/sections/1/refresh", {"path": f"/data/movies/{name}"}) in world.scans
    assert ("jf.test", "/Library/Media/Updated", {"Updates": [{"Path": folder, "UpdateType": "Modified"}]}) in world.scans
    assert ("emby.test", "/emby/Library/Media/Updated", {"Updates": [{"Path": folder, "UpdateType": "Modified"}]}) in world.scans
    assert len(world.scans) == 3


async def test_a_wrong_token_doesnt_stop_anything(services, world, sessionmaker_):
    await services.store.update({"plex_url": "http://plex.test:32400", "plex_api_key": "wrong"})
    await _sync_alpha(services, world)
    await services.library.notify_written((await _movie(sessionmaker_)).id, None)
    assert world.scans == []


async def test_connection_test_lists_the_libraries(client):
    r = (await client.post("/api/connections/test", json={"kind": "plex", "url": "http://plex.test:32400", "api_key": "plex-token"})).json()
    assert r == {"ok": True, "version": "1.41.3", "app": "Plex", "libraries": ["Movies", "TV"]}
    r = (await client.post("/api/connections/test", json={"kind": "jellyfin", "url": "http://jf.test:8096", "api_key": "jf-key"})).json()
    assert r["ok"] and r["libraries"] == ["Movies", "Shows"]
    r = (await client.post("/api/connections/test", json={"kind": "jellyfin", "url": "http://jf.test:8096", "api_key": "nope"})).json()
    assert not r["ok"] and "unauthorized" in r["error"]


async def test_emby_has_its_own_connection(client, world):
    test = {"kind": "emby", "url": "http://emby.test:8096", "api_key": "emby-key"}
    r = (await client.post("/api/connections/test", json=test)).json()
    assert r == {"ok": True, "version": "4.9.1.80", "app": "Emby", "libraries": ["Movies"]}
    assert not (await client.post("/api/connections/test", json={**test, "api_key": "nope"})).json()["ok"]
    world.extra["other.test"] = lambda req: httpx.Response(200, json={"ProductName": "Jellyfin Server", "Version": "10.10.7"})
    r = (await client.post("/api/connections/test", json={**test, "url": "http://other.test"})).json()
    assert r["app"] == "Jellyfin"  # the page says that this is the address of Jellyfin
    assert (await client.patch("/api/settings", json={"emby_api_key": "emby-key-123456"})).status_code == 200
    shown = await client.get("/api/settings")
    assert shown.json()["emby_api_key"]["set"] and "emby-key-123456" not in shown.text
