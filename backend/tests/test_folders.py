"""Media folders: a library without Radarr and Sonarr."""
import asyncio
import os
import time

import httpx
import pytest
from sqlalchemy import select

from app.models import Episode, MediaFolder, Movie, Season, Show, WrittenFile
from app.services import artwork as A
from app.services import folders as F
from app.services import naming

from .conftest import SRT_EN, make_video

HE = "1\n00:00:01,000 --> 00:00:02,000\nשלום לכולם\n"
OFF = {"radarr_url": "", "radarr_api_key": "", "sonarr_url": "", "sonarr_api_key": ""}


@pytest.fixture
async def fs(services, monkeypatch):
    """The folder service with nothing else connected."""
    monkeypatch.setattr(F, "places", lambda: [str(services.media)])
    await services.store.update(OFF)
    services.folders.settle = services.folders.quiet_for = 0
    return services.folders


async def rows(sm, model):
    async with sm() as s:
        return list((await s.execute(select(model).order_by(model.id))).scalars())


def video(folder, name, size=30, **subs):
    v = make_video(folder, name, {k.replace("_", "."): t for k, t in subs.items()})
    v.write_bytes(b"\x1aE\xdf\xa3" + name.encode() + b"0" * size)  # no two the same size and time by accident
    return v


async def test_movies_and_shows_are_read_from_their_names(fs, services, sessionmaker_):
    video(services.media / "movies" / "Heat (1995)", "Heat.1995.1080p", en=SRT_EN)
    video(services.media / "tv" / "Dark (2017)" / "Season 1", "Dark - S01E01 - Secrets", en=SRT_EN, he=HE)
    video(services.media / "tv" / "Dark (2017)" / "Season 1", "Dark - S01E02")
    video(services.media / "tv" / "Dark (2017)" / "Season 2", "Dark - S02E01")
    assert not fs.active
    await fs.add(str(services.media / "movies"), "movies")
    await fs.add(str(services.media / "tv"), "shows")
    assert fs.active
    out = await fs.look()
    assert (out.movies, out.episodes, out.unknown) == (1, 3, 0) and out.message() == "1 new movie, 3 new episodes"

    (m,) = await rows(sessionmaker_, Movie)
    assert (m.title, m.year, m.from_folder, m.include) == ("Heat", 1995, True, True)
    assert [s.lang for s in m.subtitles] == ["en"]
    (show,) = await rows(sessionmaker_, Show)
    assert (show.title, show.year, show.from_folder) == ("Dark", 2017, True)
    eps = await rows(sessionmaker_, Episode)
    assert [(e.season_number, e.episode_number, e.title) for e in eps] == [(1, 1, "Secrets"), (1, 2, None), (2, 1, None)]
    assert sorted(s.lang for s in eps[0].subtitles) == ["en", "he"]
    assert [s.number for s in await rows(sessionmaker_, Season)] == [1, 2]

    again = await fs.look()
    assert again.message() == "nothing new, 4 videos"
    assert [e.id for e in await rows(sessionmaker_, Episode)] == [e.id for e in eps]


async def test_a_new_subtitle_is_seen_at_the_next_look(fs, services, sessionmaker_):
    d = services.media / "movies" / "Heat (1995)"
    video(d, "Heat", en=SRT_EN)
    await fs.add(str(services.media / "movies"), "movies")
    await fs.look()
    (d / "Heat.he.srt").write_text(HE, encoding="utf-8")
    await fs.look()
    (m,) = await rows(sessionmaker_, Movie)
    assert sorted(s.lang for s in m.subtitles) == ["en", "he"]


async def test_the_preview_changes_nothing(fs, services, sessionmaker_):
    video(services.media / "movies", "Heat.1995")
    video(services.media / "movies", "00012")
    p = await fs.preview(str(services.media / "movies"), "movies")
    assert [(m["title"], m["year"]) for m in p["movies"]] == [("Heat", 1995)]
    assert p["unknown_count"] == 1 and p["unknown"][0]["needs"] == "movie" and p["can_write"]
    assert not await rows(sessionmaker_, Movie) and not await rows(sessionmaker_, MediaFolder)
    assert not [f for f in os.listdir(services.media / "movies") if f.startswith(".transarr")]


async def test_a_folder_outside_the_mounts_is_refused(fs, services, tmp_path):
    (tmp_path / "private").mkdir()
    for path in (str(tmp_path / "private"), str(services.media / ".." / "private"), str(services.media / "nope")):
        with pytest.raises(F.FolderError):
            await fs.preview(path, "movies")
    await fs.add(str(services.media / "tv"), "shows")
    with pytest.raises(F.FolderError):
        await fs.add(str(services.media / "tv") + os.sep, "shows")


async def test_a_file_that_is_still_growing_waits(fs, services, sessionmaker_):
    v = video(services.media / "movies", "Heat.1995")
    await fs.add(str(services.media / "movies"), "movies")
    fs.quiet_for = 60
    out = await fs.look()
    assert out.waiting == 1 and out.message() == "1 file still being copied" and not await rows(sessionmaker_, Movie)
    os.utime(v, (time.time() - 100, time.time() - 100))
    assert (await fs.look()).movies == 1


def test_growing_is_seen_even_with_an_old_date(tmp_path):
    v = tmp_path / "a.mkv"
    v.write_bytes(b"1")
    os.utime(v, (1e9, 1e9))
    seen = F.walk(str(tmp_path)).files
    assert F.still_growing(seen, 60) == set()
    v.write_bytes(b"12")
    os.utime(v, (1e9, 1e9))
    assert F.still_growing(seen, 60) == {str(v)}


async def test_names_that_say_nothing_are_asked_for(fs, services, sessionmaker_):
    video(services.media / "movies", "00012")
    video(services.media / "tv" / "misc", "S01E01")
    video(services.media / "tv" / "misc", "S01E02")
    video(services.media / "tv", "Something")
    await fs.add(str(services.media / "movies"), "movies")
    await fs.add(str(services.media / "tv"), "shows")
    # "misc" would do as the name of a show, so it is one until someone says otherwise
    await fs.look()
    listed = {u["name"]: u for r in await fs.listing() for u in r["unknown"]}
    assert set(listed) == {"00012.mkv", "Something.mkv"} and listed["Something.mkv"]["needs"] == "episode"

    await fs.say_file(listed["00012.mkv"]["path"], False, "movie", "Heat", 1995, None, None)
    assert sum(r["unknown_count"] for r in await fs.listing()) == 1  # gone from the list at once
    await fs.say_file(listed["Something.mkv"]["path"], False, "episode", "Dark", 2017, 1, 4)
    await fs.look()
    assert [(m.title, m.year, m.title_fixed) for m in await rows(sessionmaker_, Movie)] == [("Heat", 1995, True)]
    assert {(s.title, s.year) for s in await rows(sessionmaker_, Show)} == {("Misc", None), ("Dark", 2017)}
    assert all(not r["unknown"] for r in await fs.listing())


async def test_one_answer_for_a_whole_folder(fs, services, sessionmaker_):
    for n in ("S01E01", "S01E02"):
        video(services.media / "tv", n)
    await fs.add(str(services.media / "tv"), "shows")
    await fs.look()
    (r,) = await fs.listing()
    assert r["unknown_count"] == 2 and r["unknown"][0]["needs"] == "show"
    await fs.say_file(r["unknown"][0]["path"], True, "episode", "Dark", 2017, None, None)
    await fs.look()
    video(services.media / "tv", "S01E03")  # and for the ones that come later
    await fs.look()
    assert [e.episode_number for e in await rows(sessionmaker_, Episode)] == [1, 2, 3]
    assert [s.title for s in await rows(sessionmaker_, Show)] == ["Dark"]


async def test_leaving_a_file_out_and_taking_it_back(fs, services):
    v = video(services.media / "movies", "00012")
    await fs.add(str(services.media / "movies"), "movies")
    await fs.look()
    await fs.leave_out([str(v)])
    await fs.look()
    (r,) = await fs.listing()
    assert (r["unknown_count"], r["left_out"]) == (0, 1)
    await fs.take_back()
    await fs.look()
    assert (await fs.listing())[0]["unknown_count"] == 1


async def test_correcting_a_show_also_counts_for_new_episodes(fs, services, sessionmaker_):
    d = services.media / "tv"
    video(d, "Drak.S01E01")
    await fs.add(str(d), "shows")
    await fs.look()
    (show,) = await rows(sessionmaker_, Show)
    assert await fs.rename("Dark", 2017, None, show_id=show.id) is False
    video(d, "Drak.S01E02")
    await fs.look()
    (same,) = await rows(sessionmaker_, Show)
    assert (same.id, same.title, same.year, same.title_fixed) == (show.id, "Dark", 2017, True)
    assert len(await rows(sessionmaker_, Episode)) == 2


async def test_a_corrected_show_joins_the_one_that_is_there(fs, services, sessionmaker_):
    d = services.media / "tv"
    video(d, "Drak.S01E01")
    video(d, "Dark.S01E02")
    await fs.add(str(d), "shows")
    await fs.look()
    wrong = next(s for s in await rows(sessionmaker_, Show) if s.title == "Drak")
    assert await fs.rename("Dark", None, None, show_id=wrong.id) is True
    await fs.look()
    assert [s.title for s in await rows(sessionmaker_, Show)] == ["Dark"]
    assert len(await rows(sessionmaker_, Episode)) == 2


async def test_a_renamed_or_better_file_keeps_its_place(fs, services, sessionmaker_):
    d = services.media / "movies"
    v = video(d, "heat 1995")
    video(d, "Up.2009")
    await fs.add(str(d), "movies")
    await fs.look()
    before = {m.title: m.id for m in await rows(sessionmaker_, Movie)}
    v.rename(d / "Something Else (2001).mkv")  # the same file, renamed
    (d / "Up.2009.mkv").unlink()
    video(d, "Up.2009.2160p", size=99)  # another copy of the same movie
    out = await fs.look()
    after = {m.title: m for m in await rows(sessionmaker_, Movie)}
    assert (out.movies, out.removed) == (0, 0)
    assert after["Up"].id == before["Up"] and after["Up"].file_path.endswith("2160p.mkv")
    assert after["Something Else"].id == before["Heat"]


async def test_a_better_copy_still_arriving_doesnt_drop_the_title(fs, services, sessionmaker_):
    d = services.media / "movies"
    for n in ("Up.2009", "Heat.1995"):
        os.utime(video(d, n), (1e9, 1e9))
    await fs.add(str(d), "movies")
    fs.quiet_for = 60
    await fs.look()
    (d / "Up.2009.mkv").unlink()
    video(d, "Up.2009.2160p", size=99)
    out = await fs.look()
    assert (out.waiting, out.removed) == (1, 0) and len(await rows(sessionmaker_, Movie)) == 2


async def test_deleted_files_leave_and_an_empty_disk_does_not_empty_the_library(fs, services, sessionmaker_):
    d = services.media / "movies"
    vs = [video(d, f"Movie {c} (2001)") for c in "ABCDEFGH"]
    await fs.add(str(d), "movies")
    await fs.look()
    vs[0].unlink()
    assert (await fs.look()).removed == 1 and len(await rows(sessionmaker_, Movie)) == 7
    for v in vs[1:]:
        v.unlink()
    out = await fs.look()
    assert out.errors and out.removed == 0 and len(await rows(sessionmaker_, Movie)) == 7  # empty: like an unplugged disk
    f = (await services.folders.listing())[0]
    assert f["error"] == "It's empty." and f["movies"] == 7  # the numbers stay with the titles
    (d / "readme.txt").write_text("x")
    out = await fs.look()
    assert (out.held, out.removed) == (7, 0) and "wait for your OK" in out.message()
    assert (await fs.look(confirm_removed=True)).removed == 7 and not await rows(sessionmaker_, Movie)


async def test_removing_a_folder_keeps_its_files(fs, services, sessionmaker_):
    v = video(services.media / "tv", "Dark.S01E01", he=HE)
    fid = await fs.add(str(services.media / "tv"), "shows")
    await fs.look()
    assert await fs.remove(fid) == 1
    assert v.exists() and not fs.active
    assert not await rows(sessionmaker_, Episode) and not await rows(sessionmaker_, Show) and not await rows(sessionmaker_, Season)


async def test_changing_what_a_folder_holds(fs, services, sessionmaker_):
    video(services.media / "tv", "Dark.S01E01")
    fid = await fs.add(str(services.media / "tv"), "movies")
    await fs.look()
    assert (await fs.listing())[0]["unknown"][0]["needs"] == "kind"
    await fs.change(fid, "mixed")
    await fs.look()
    assert len(await rows(sessionmaker_, Episode)) == 1


async def test_a_folder_inside_a_folder_is_read_once(fs, services, sessionmaker_):
    video(services.media / "movies", "Heat.1995")
    video(services.media / "tv", "Dark.S01E01")
    await fs.add(str(services.media), "mixed")
    await fs.add(str(services.media / "tv"), "shows")
    await fs.look()
    assert len(await rows(sessionmaker_, Movie)) == 1 and len(await rows(sessionmaker_, Episode)) == 1


# ------------------------------------------------------------------ next to Radarr and Sonarr
ON = {"radarr_url": "http://radarr.test", "radarr_api_key": "rk-123456789", "sonarr_url": "http://sonarr.test", "sonarr_api_key": "sk-123456789"}


async def test_no_file_shows_up_twice(fs, services, world, sessionmaker_):
    await services.store.update(ON)
    video(services.media / "movies" / "Heat", "Heat")
    video(services.media / "movies", "Up.2009")
    video(services.media / "tv" / "Dark" / "Season 1", "Dark S01E01")
    world.add_movie(1, "Heat", "/movies/Heat/Heat.mkv")
    world.add_series(7, "Dark", "/tv/Dark", [(1, 1, "/tv/Dark/Season 1/Dark S01E01.mkv")])
    await services.library.sync_movies()
    await services.library.sync_shows()
    await fs.add(str(services.media), "mixed")
    out = await fs.look()
    assert (out.movies, out.episodes) == (1, 0) and (await fs.listing())[0]["elsewhere"] == 2
    # and a sync leaves the folder's titles alone
    assert (await services.library.sync_movies()).removed == 0
    assert (await services.library.sync_shows()).removed == 0
    assert sorted(m.title for m in await rows(sessionmaker_, Movie)) == ["Heat", "Up"]


async def test_radarr_and_sonarr_take_over_and_give_back(fs, services, world, sessionmaker_):
    video(services.media / "movies" / "Heat", "Heat")
    video(services.media / "tv" / "Dark" / "Season 1", "Dark S01E01")
    video(services.media / "tv" / "Dark" / "Season 1", "Dark S01E02")
    await fs.add(str(services.media), "mixed")
    await fs.look()
    ids = [[x.id for x in await rows(sessionmaker_, m)] for m in (Movie, Show, Episode)]
    world.add_movie(1, "Heat", "/movies/Heat/Heat.mkv", year=1995)
    world.add_series(7, "Dark", "/tv/Dark", [(1, 1, "/tv/Dark/Season 1/Dark S01E01.mkv"), (1, 2, "/tv/Dark/Season 1/Dark S01E02.mkv")])
    await services.store.update(ON)
    await services.library.sync_movies()
    await services.library.sync_shows()
    assert [[x.id for x in await rows(sessionmaker_, m)] for m in (Movie, Show, Episode)] == ids
    assert [m.radarr_id for m in await rows(sessionmaker_, Movie)] == [1] and [s.sonarr_id for s in await rows(sessionmaker_, Show)] == [7]
    await fs.look()
    assert [[x.id for x in await rows(sessionmaker_, m)] for m in (Movie, Show, Episode)] == ids

    await services.store.update(OFF)
    out = await fs.look()
    assert (out.movies, out.episodes, out.removed) == (0, 0, 0)
    assert [[x.id for x in await rows(sessionmaker_, m)] for m in (Movie, Show, Episode)] == ids
    (m,), (s,) = await rows(sessionmaker_, Movie), await rows(sessionmaker_, Show)
    assert m.from_folder and s.from_folder and (m.title, m.year, m.poster_url) == ("Heat", 1995, "http://img/1.jpg")


async def test_bazarr_is_not_asked_about_a_folder(fs, services, world, sessionmaker_):
    await services.store.update({"bazarr_url": "http://bazarr.test", "bazarr_api_key": "bk-123456789"})
    video(services.media / "movies", "Heat.1995", en=SRT_EN)
    await fs.add(str(services.media / "movies"), "movies")
    await fs.look()
    (m,) = await rows(sessionmaker_, Movie)
    await services.library.notify_written(m.id, None)
    assert not world.commands


async def test_a_translation_from_a_folder(fs, services, client, sessionmaker_):
    video(services.media / "movies", "Heat.1995", en=SRT_EN)
    await fs.add(str(services.media / "movies"), "movies")
    await fs.look()
    wall = (await client.get("/api/library/wall")).json()
    assert wall["connected"] and wall["items"][0]["state"] == "need"
    r = await client.post(f"/api/movies/{wall['items'][0]['id']}/translate", json={})
    assert r.json()["queued"] == 1
    services.translator.start()
    for _ in range(200):  # the file is there a moment before it is noted down as ours
        async with sessionmaker_() as s:
            written = list((await s.execute(select(WrittenFile))).scalars())
        if written:
            break
        await asyncio.sleep(0.05)
    assert [w.kind for w in written] == ["movie"]
    assert (services.media / "movies" / "Heat.1995.he.srt").exists()


# ------------------------------------------------------------------ TMDB, Plex and Jellyfin
def tmdb(calls):
    def answer(req: httpx.Request) -> httpx.Response:
        calls.append((req.url.path, dict(req.url.params)))
        p = req.url.path
        if req.url.params.get("api_key") != "tmdbkey123456":
            return httpx.Response(401, json={"status_message": "Invalid API key"})
        if p == "/3/search/movie":
            hit = {"id": 949, "title": "Heat", "original_title": "Heat", "release_date": "1995-12-15", "poster_path": "/heat.jpg", "backdrop_path": "/wide.jpg"}
            return httpx.Response(200, json={"results": [hit] if req.url.params["query"].lower() == "heat" else []})
        if p == "/3/search/tv":
            return httpx.Response(200, json={"results": [{"id": 70523, "name": "Dark", "original_name": "Dark", "first_air_date": "2017-12-01", "poster_path": "/dark.jpg"}]})
        if p == "/3/tv/70523":
            return httpx.Response(200, json={"id": 70523, "name": "Dark", "first_air_date": "2017-12-01", "poster_path": "/dark.jpg", "external_ids": {"tvdb_id": 334824}})
        if p == "/3/tv/70523/season/1":
            return httpx.Response(200, json={"episodes": [{"episode_number": 1, "name": "Secrets", "air_date": "2017-12-01"}]})
        return httpx.Response(200, json={"success": True})
    return answer


async def test_posters_and_titles_from_tmdb(fs, services, world, client, sessionmaker_):
    calls: list = []
    world.extra["api.themoviedb.org"] = tmdb(calls)
    video(services.media / "movies", "heat.1995")
    video(services.media / "movies", "My Holiday")
    video(services.media / "tv", "dark.s01e01")
    await fs.add(str(services.media), "mixed")
    assert (await client.post("/api/folders/tmdb", json={"api_key": "wrong-key-1234"})).json()["ok"] is False
    assert not services.store["tmdb_api_key"]
    assert (await client.post("/api/folders/tmdb", json={"api_key": "tmdbkey123456"})).json() == {"ok": True}
    assert "tmdbkey123456" not in (await client.get("/api/settings")).text
    await fs.look()
    got = {m.title: m for m in await rows(sessionmaker_, Movie)}
    assert got["Heat"].poster_url == "https://image.tmdb.org/t/p/original/heat.jpg" and got["Heat"].tmdb_id == 949
    assert got["Heat"].backdrop_url == "https://image.tmdb.org/t/p/original/wide.jpg"
    assert got["My Holiday"].poster_url is None
    (show,) = await rows(sessionmaker_, Show)
    assert (show.title, show.year, show.tvdb_id) == ("Dark", 2017, 334824)
    assert [(e.title, e.air_date) for e in await rows(sessionmaker_, Episode)] == [("Secrets", "2017-12-01")]
    asked = len(calls)
    await fs.look()
    assert len(calls) == asked  # not again at every look


async def test_a_doubtful_match_gets_no_poster():
    from app.connectors.tmdb import Found, best

    a, b = Found("movie", 1, "Heat", 1995, None), Found("movie", 2, "Heat", 2013, None)
    assert best([b, a], "heat", 1995) is a and best([b, a], "heat", 1994) is a
    assert best([a, b], "heat", 1980) is None and best([a], "Heat Wave", None) is None
    assert best([Found("movie", 3, "Mission: Impossible - Fallout", 2018, None)], "Mission Impossible Fallout", 2018)


async def test_a_typed_title_is_kept(fs, services, world, sessionmaker_):
    world.extra["api.themoviedb.org"] = tmdb([])
    await services.store.update({"tmdb_api_key": "tmdbkey123456"})
    video(services.media / "movies", "Holiday.1995")
    await fs.add(str(services.media / "movies"), "movies")
    await fs.look()
    (m,) = await rows(sessionmaker_, Movie)
    await fs.rename("HEAT", 1995, None, movie_id=m.id)
    await fs.look()
    (m,) = await rows(sessionmaker_, Movie)
    assert m.title == "HEAT" and m.poster_url.endswith("/heat.jpg")


async def test_posters_from_plex(fs, services, world, client, sessionmaker_):
    def plex(req: httpx.Request) -> httpx.Response:
        assert req.headers["X-Plex-Token"] == "plex-token"
        if req.url.path == "/library/sections":
            return httpx.Response(200, json={"MediaContainer": {"Directory": [{"key": "1", "type": "movie", "title": "M", "Location": []}]}})
        if req.url.path == "/library/sections/1/all":
            return httpx.Response(200, json={"MediaContainer": {"Metadata": [{"title": "Heat", "year": 1995, "thumb": "/library/metadata/5/thumb/1", "Guid": [{"id": "tmdb://949"}],
                                                                              "Media": [{"Part": [{"file": "/data/movies/ht95.mkv"}]}]}]}})
        return httpx.Response(200, content=b"\xff\xd8pic", headers={"content-type": "image/jpeg"})

    world.extra["plex2.test"] = plex
    await services.store.update({"plex_url": "http://plex2.test", "plex_api_key": "plex-token"})
    video(services.media / "movies", "ht95")
    await fs.add(str(services.media / "movies"), "movies")
    await fs.look()
    (m,) = await rows(sessionmaker_, Movie)
    assert (m.title, m.year, m.tmdb_id, m.poster_url) == ("Heat", 1995, 949, f"/api/posters/movie-{m.id}.jpg")
    assert (await client.get(m.poster_url)).content == b"\xff\xd8pic"
    assert await services.notifier.poster(m.poster_url) == b"\xff\xd8pic"
    assert (await client.get("/api/posters/..%2Ftransarr.db")).status_code == 404 and A.local_file("/api/posters/../x") is None


async def test_posters_from_emby(fs, services, world, sessionmaker_):
    def emby(req: httpx.Request) -> httpx.Response:
        assert req.headers["X-Emby-Token"] == "emby-key-1"
        if req.url.path == "/emby/Items":
            return httpx.Response(200, json={"Items": [{"Id": "7", "Type": "Movie", "Name": "Heat", "ProductionYear": 1995, "Path": "/films/ht95.mkv",
                                                        "ImageTags": {"Primary": "x"}, "ProviderIds": {"Tmdb": "949"}}]})
        assert req.url.path == "/emby/Items/7/Images/Primary"
        return httpx.Response(200, content=b"\xff\xd8pic", headers={"content-type": "image/jpeg"})

    world.extra["emby2.test"] = emby
    await services.store.update({"emby_url": "http://emby2.test", "emby_api_key": "emby-key-1"})
    video(services.media / "movies", "ht95")
    await fs.add(str(services.media / "movies"), "movies")
    await fs.look()
    (m,) = await rows(sessionmaker_, Movie)
    assert (m.title, m.tmdb_id, m.poster_url) == ("Heat", 949, f"/api/posters/movie-{m.id}.jpg")


# ------------------------------------------------------------------ the page
async def test_the_page(fs, services, client):
    video(services.media / "movies", "Heat.1995")
    top = (await client.get("/api/folders/browse")).json()
    assert [f["name"] for f in top["folders"]] == ["movies", "tv"] and top["parent"] is None
    assert (await client.get("/api/folders/browse", params={"path": str(services.media.parent)})).status_code == 422
    p = (await client.post("/api/folders/preview", json={"path": top["folders"][0]["path"], "kind": "movies"})).json()
    assert p["movie_count"] == 1
    fid = (await client.post("/api/folders", json={"path": p["path"], "kind": "movies"})).json()["id"]
    for _ in range(100):
        got = (await client.get("/api/folders")).json()
        if got["folders"][0]["looked_at"] and not got["looking"]:
            break
        await __import__("asyncio").sleep(0.02)
    assert got["folders"][0]["movies"] == 1
    m = (await client.get("/api/movies")).json()["items"][0]
    assert m["from_folder"] and (await client.post("/api/folders/rename", json={"movie_id": m["id"], "title": "Heat!", "year": 1995})).json() == {"joins": False}
    task = next(t for t in (await client.get("/api/tasks")).json() if t["name"] == "folders_sync")
    assert task["enabled"] and task["schedule"] == "*/15 * * * *" and task["next_run_at"]
    await services.store.update({"folders_schedule": ""})  # only when I press Look now
    task = next(t for t in (await client.get("/api/tasks")).json() if t["name"] == "folders_sync")
    assert task["next_run_at"] is None
    assert (await client.delete(f"/api/folders/{fid}")).json() == {"removed": 1}
    assert (await client.post("/api/library/sync")).json() == {"started": False, "running": False}


def test_show_folder():
    assert naming.show_folder("Dark (2017)/Season 1/x.mkv") == "Dark (2017)" and naming.show_folder("x.mkv") is None
