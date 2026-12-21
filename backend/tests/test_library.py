"""Library sync against mocked Radarr/Sonarr, subtitle indexing, path mapping and detection."""
from sqlalchemy import select

from app.connectors.base import PathMappings
from app.models import Episode, Movie, Season, Show, Subtitle
from app.services import library as L
from app.api.routes_library import _wall_state
from app.api.views import target_states
from app.services.selection import missing_targets, pick_source, target_state

from .conftest import SRT_EN, make_video


def test_path_mappings_longest_prefix_wins():
    m = PathMappings([("/data", "/media"), ("/data/movies", "/mnt/films")])
    assert m.map("/data/movies/X/x.mkv") == "/mnt/films/X/x.mkv"
    assert m.map("/data/tv/S/e.mkv") == "/media/tv/S/e.mkv"
    assert m.map("/datastore/x.mkv") == "/datastore/x.mkv"  # prefix must end at a path boundary
    assert m.unmap("/mnt/films/X/x.mkv") == "/data/movies/X/x.mkv"


def test_path_mapping_windows_remote():
    m = PathMappings([("D:\\Media\\Movies", "/media/movies")])
    assert m.map("d:\\media\\movies\\X\\x.mkv") == "/media/movies/X/x.mkv"


def test_locate_finds_mount_point(tmp_path):
    media = tmp_path / "media"
    (media / "movies" / "Up (2009)").mkdir(parents=True)
    (media / "movies" / "Up (2009)" / "Up.mkv").write_bytes(b"x")
    assert L.locate("/data/movies/Up (2009)/Up.mkv", media) == ("/data", media.as_posix())
    assert L.locate("/volume1/data/movies/Up (2009)/Up.mkv", media) == ("/volume1/data", media.as_posix())
    assert L.locate("/nowhere/else.mkv", media) is None


async def test_sync_movies_indexes_subtitles(services, world, sessionmaker_):
    md = services.media / "movies"
    make_video(md / "Alpha (2020)", "Alpha", {"en": SRT_EN, "en.sdh": SRT_EN})
    make_video(md / "Beta (2021)", "Beta", {"en": SRT_EN, "he": "1\n00:00:01,000 --> 00:00:02,000\nשלום לכולם\n"})
    make_video(md / "Gamma (2022)", "Gamma", {"he": SRT_EN})  # mislabelled: English inside a .he.srt
    world.add_movie(1, "Alpha", "/movies/Alpha (2020)/Alpha.mkv")
    world.add_movie(2, "Beta", "/movies/Beta (2021)/Beta.mkv")
    world.add_movie(3, "Gamma", "/movies/Gamma (2022)/Gamma.mkv")
    world.add_movie(4, "Not Downloaded", None)
    world.add_movie(5, "Lost", "/movies/Lost (2000)/Lost.mkv")

    summary = await services.library.sync_movies()
    assert not summary.errors
    assert summary.total == 4 and summary.added == 4 and summary.missing_files == 1

    async with sessionmaker_() as s:
        movies = {m.title: m for m in (await s.execute(select(Movie))).scalars()}
    assert set(movies) == {"Alpha", "Beta", "Gamma", "Lost"}
    alpha, beta, gamma = movies["Alpha"], movies["Beta"], movies["Gamma"]
    assert alpha.poster_url == "http://img/1.jpg"
    assert sorted((x.lang, x.caption) for x in alpha.subtitles) == [("en", "none"), ("en", "sdh")]
    assert pick_source(alpha.subtitles, ["en"], ["he"]).caption == "none"  # full subs preferred over SDH
    assert missing_targets(alpha.subtitles, ["he"]) == ["he"]
    assert target_state(beta.subtitles, "he") == "have"
    assert target_state(gamma.subtitles, "he") == "invalid"
    assert movies["Lost"].file_missing


async def test_resync_removes_and_updates(services, world, sessionmaker_):
    make_video(services.media / "movies" / "A", "A", {"en": SRT_EN})
    world.add_movie(1, "A", "/movies/A/A.mkv")
    world.add_movie(2, "B", "/movies/B/B.mkv")
    await services.library.sync_movies()
    world.movies = [m for m in world.movies if m["id"] == 1]
    world.movies[0]["title"] = "A (renamed)"
    summary = await services.library.sync_movies()
    assert summary.removed == 1
    async with sessionmaker_() as s:
        titles = [m.title for m in (await s.execute(select(Movie))).scalars()]
    assert titles == ["A (renamed)"]


async def test_sync_keeps_include_flag(services, world, sessionmaker_):
    make_video(services.media / "movies" / "A", "A", {"en": SRT_EN})
    world.add_movie(1, "A", "/movies/A/A.mkv")
    await services.library.sync_movies()
    async with sessionmaker_() as s:
        m = (await s.execute(select(Movie))).scalar_one()
        m.include = False
        await s.commit()
    await services.library.sync_movies()
    async with sessionmaker_() as s:
        assert (await s.execute(select(Movie))).scalar_one().include is False


async def test_sync_shows_without_n_plus_one(services, world, sessionmaker_):
    tv = services.media / "tv" / "Show"
    make_video(tv / "Season 1", "Show.S01E01", {"en": SRT_EN})
    make_video(tv / "Season 1", "Show.S01E02", {"en": SRT_EN, "he": "1\n00:00:01,000 --> 00:00:02,000\nשלום\n"})
    make_video(tv / "Season 2", "Show.S02E01")
    world.add_series(7, "Show", "/tv/Show", [
        (1, 1, "/tv/Show/Season 1/Show.S01E01.mkv"),
        (1, 2, "/tv/Show/Season 1/Show.S01E02.mkv"),
        (2, 1, "/tv/Show/Season 2/Show.S02E01.mkv"),
        (2, 2, None),  # not downloaded
    ])
    summary = await services.library.sync_shows()
    assert not summary.errors and summary.total == 1
    async with sessionmaker_() as s:
        show = (await s.execute(select(Show))).scalar_one()
        seasons = sorted(x.number for x in (await s.execute(select(Season))).scalars())
        eps = {(e.season_number, e.episode_number): e for e in (await s.execute(select(Episode))).scalars()}
    assert show.title == "Show" and seasons == [1, 2]
    assert set(eps) == {(1, 1), (1, 2), (2, 1)}
    assert missing_targets(eps[(1, 1)].subtitles, ["he"]) == ["he"]
    assert missing_targets(eps[(1, 2)].subtitles, ["he"]) == []
    assert pick_source(eps[(2, 1)].subtitles, ["en"], ["he"]) is None


async def test_unmapped_paths_report_missing_files(services, world, sessionmaker_):
    world.add_movie(1, "Elsewhere", "/srv/films/E/E.mkv")
    summary = await services.library.sync_movies()
    assert summary.missing_files == 1
    assert "1 file not found" in summary.message()


async def test_detect_mappings_proposes_prefix(services, world, monkeypatch, tmp_path):
    media = tmp_path / "mediaroot"
    make_video(media / "movies" / "Up (2009)", "Up", {"en": SRT_EN})
    make_video(media / "tv" / "Show", "Show.S01E01")
    world.add_movie(1, "Up", "/data/movies/Up (2009)/Up.mkv")
    world.add_series(3, "Show", "/data/tv/Show", [(1, 1, "/data/tv/Show/Show.S01E01.mkv")])
    from app import config

    monkeypatch.setattr(config.get_settings(), "media_dir", media)
    result = await services.library.detect_mappings()
    assert result["proposals"][0]["remote_prefix"] == "/data"
    assert result["proposals"][0]["local_prefix"] == media.as_posix()
    assert result["proposals"][0]["matched"] == 2
    assert result["root_folders"] == {"radarr": ["/movies"], "sonarr": ["/tv"]}


async def test_embedded_subtitles_indexed(services, world, sessionmaker_, monkeypatch):
    from app.connectors import probe as probe_mod

    make_video(services.media / "movies" / "E", "E")
    world.add_movie(1, "E", "/movies/E/E.mkv")

    async def fake_probe(path, cache=None):
        return probe_mod.ProbeResult(subtitles=[
            probe_mod.SubStream(2, "subrip", "en"),
            probe_mod.SubStream(3, "hdmv_pgs_subtitle", "fr"),
            probe_mod.SubStream(4, "subrip", "en", forced=True),
        ])

    monkeypatch.setattr(L.probe_mod, "probe", fake_probe)
    await services.store.update({"use_embedded_subtitles": True})
    await services.library.sync_movies()
    async with sessionmaker_() as s:
        m = (await s.execute(select(Movie))).scalar_one()
    kinds = sorted((x.kind, x.lang, x.caption) for x in m.subtitles)
    assert kinds == [("embedded", "en", "forced"), ("embedded", "en", "none"), ("image", "fr", "none")]
    src = pick_source(m.subtitles, ["en"], ["he"])
    assert src.path.endswith("::stream=2")


def _sub(kind, caption, path, lang="en"):
    return Subtitle(kind=kind, caption=caption, path=path, lang=lang, fmt="srt", created_by_us=False, valid=True)


def test_a_file_comes_before_a_track_inside_the_video():
    """Fallout: en.hi.srt was next to the video, but a 6.8 GB file was read for its track without sound notes."""
    subs = [_sub("embedded", "none", "a.mkv::stream=2"), _sub("sidecar", "sdh", "a.en.hi.srt")]
    assert pick_source(subs, ["en"], ["he"]).path == "a.en.hi.srt"
    assert pick_source([*subs, _sub("sidecar", "none", "a.en.srt")], ["en"], ["he"]).path == "a.en.srt"
    assert pick_source([subs[0], _sub("sidecar", "sdh", "a.fr.hi.srt", "fr")], ["en", "fr"], ["he"]).kind == "embedded"


async def test_hebrew_only_inside_the_video_still_needs_a_file(services, world, sessionmaker_, monkeypatch):
    """The user deleted he.srt, synced, and the title still said "Hebrew ready" because of a built-in track."""
    folder = services.media / "movies" / "E"
    make_video(folder, "E", {"en": SRT_EN, "he": "1\n00:00:01,000 --> 00:00:03,000\nשלום לך, מה שלומך היום\n"})
    world.add_movie(1, "E", "/movies/E/E.mkv")

    async def fake_probe(path, cache=None):
        return L.probe_mod.ProbeResult(subtitles=[L.probe_mod.SubStream(2, "subrip", "en"), L.probe_mod.SubStream(17, "subrip", "he")])

    async def look() -> tuple[str, bool, str]:
        await services.library.sync_movies()
        async with sessionmaker_() as s:
            m = (await s.execute(select(Movie))).scalar_one()
            t = target_states(m.subtitles, services.store)["he"]
            return t["state"], t["in_video"], _wall_state(m, services, {})

    monkeypatch.setattr(L.probe_mod, "probe", fake_probe)
    await services.store.update({"use_embedded_subtitles": True})
    assert await look() == ("have", True, "ready")
    (folder / "E.he.srt").unlink()
    assert await look() == ("missing", True, "need")
    await services.store.update({"count_embedded_targets": True})
    assert await look() == ("have", True, "ready")
