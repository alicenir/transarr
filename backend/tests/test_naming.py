"""Reading titles, seasons and episodes from file and folder names."""
import pytest

from app.services import naming as N

NOW = 2026


def ep(path, kind="shows", root="tv"):
    n = N.read(path, kind, root, NOW)
    assert n.kind == "episode"
    return n.title, n.year, n.season, n.episode


def mv(path, kind="movies", root="movies"):
    n = N.read(path, kind, root, NOW)
    assert n.kind == "movie"
    return n.title, n.year


@pytest.mark.parametrize("path,want", [
    ("Tulsa.King.S03E01.1080p.WEB-DL.x264-GRP.mkv", ("Tulsa King", None, 3, 1)),
    ("tulsa.king.s03e01.mkv", ("Tulsa King", None, 3, 1)),
    ("Tulsa King (2022)/Season 03/Tulsa King (2022) - S03E01 - Blood and Boots WEBDL-1080p.mkv", ("Tulsa King", 2022, 3, 1)),
    ("Tulsa.King.S03.1080p.WEB/Tulsa.King.S03E02.mkv", ("Tulsa King", None, 3, 2)),
    ("downloads/Tulsa.King.S03E02.mkv", ("Tulsa King", None, 3, 2)),
    ("The Office (US)/Season 2/2x05 - Halloween.avi", ("The Office (US)", None, 2, 5)),
    ("Star Trek The Next Generation/Season 1/TNG S01E03.mkv", ("Star Trek The Next Generation", None, 1, 3)),
    ("Friends/Season 01/02 - The One with the Sonogram.mkv", ("Friends", None, 1, 2)),
    ("Friends/Season 01/Episode 7.mkv", ("Friends", None, 1, 7)),
    ("Friends/S1/e12.mkv", ("Friends", None, 1, 12)),
    ("Friends/Specials/S00E01.mkv", ("Friends", None, 0, 1)),
    ("Friends/Specials/01 - Reunion.mkv", ("Friends", None, 0, 1)),
    ("S.W.A.T.S01E02.720p.mkv", ("S.W.A.T", None, 1, 2)),
    ("9-1-1.S01E02.720p.mkv", ("9-1-1", None, 1, 2)),
    ("24.S01E02.720p.mkv", ("24", None, 1, 2)),
    ("S01E02.mkv", None),  # of which show?
    ("24 (2001)/Season 1/24.S01E02.mkv", ("24", 2001, 1, 2)),
    ("1923.2022.S01E02.mkv", ("1923", 2022, 1, 2)),
    ("Show Name - Season 2 Episode 4.mkv", ("Show Name", None, 2, 4)),
    ("[Group] Frieren - 012 [1080p].mkv", ("Frieren", None, 1, 12)),
    ("Late.Night.2024.05.01.Guest.Name.720p.mkv", ("Late Night", None, 2024, 501)),
    ("www.site.com - Dark.S01E01.mkv", ("Dark", None, 1, 1)),
    ("Fauda.S04E01.mkv", ("Fauda", None, 4, 1)),
    ("שטיסל/עונה 1/Shtisel S01E03.mkv", ("שטיסל", None, 1, 3)),
    ("שטיסל/עונה 2/פרק 3.mkv", ("שטיסל", None, 2, 3)),
])
def test_episodes(path, want):
    if want is None:
        with pytest.raises(N.Unreadable):
            ep(path)
    else:
        assert ep(path) == want


@pytest.mark.parametrize("path,want", [
    ("The.Matrix.1999.1080p.BluRay.x264-GRP.mkv", ("The Matrix", 1999)),
    ("The Matrix (1999)/The.Matrix.1999.mkv", ("The Matrix", 1999)),
    ("The Matrix (1999)/movie.mkv", ("The Matrix", 1999)),
    ("1917 (2019)/movie.mkv", ("1917", 2019)),
    ("The Matrix (1999)/The Matrix.mkv", ("The Matrix", 1999)),
    ("Mission Impossible - Fallout (2018)/mission.impossible.fallout.2018.2160p.mkv", ("Mission Impossible - Fallout", 2018)),
    ("Blade.Runner.2049.2017.1080p.mkv", ("Blade Runner 2049", 2017)),
    ("Blade.Runner.2049.1080p.mkv", ("Blade Runner 2049", None)),
    ("Wonder.Woman.1984.2020.WEB-DL.mkv", ("Wonder Woman 1984", 2020)),
    ("2001.A.Space.Odyssey.1968.1080p.mkv", ("2001 A Space Odyssey", 1968)),
    ("1917.2019.1080p.mkv", ("1917", 2019)),
    ("2012 (2009).mkv", ("2012", 2009)),
    ("Up.2009.mkv", ("Up", 2009)),
    ("the lord of the rings 2001.avi", ("The Lord of the Rings", 2001)),
    ("Harry Potter Collection/Harry Potter and the Goblet of Fire (2005).mkv", ("Harry Potter and the Goblet of Fire", 2005)),
    ("Home Holiday.mkv", ("Home Holiday", None)),
    ("Dune Part Two (2024) {tmdb-693134}/Dune.mkv", ("Dune Part Two", 2024)),
    ("[Site] Heat 1995 REMASTERED 1080p.mkv", ("Heat", 1995)),
])
def test_movies(path, want):
    assert mv(path) == want


@pytest.mark.parametrize("path", ["movie.mkv", "00001.m2ts", "new/a8f3c1d9e2b47.mkv", "Tulsa.King.S03E01.mkv"])
def test_a_name_that_says_nothing_is_left_to_a_person(path):
    with pytest.raises(N.Unreadable):
        mv(path)


def test_a_mixed_folder_tells_them_apart():
    assert mv("Heat.1995.1080p.mkv", "mixed") == ("Heat", 1995)
    assert ep("Dark.S01E01.mkv", "mixed") == ("Dark", None, 1, 1)
    with pytest.raises(N.Unreadable):
        N.read("Heat.1995.1080p.mkv", "shows", "tv", NOW)


def test_more_than_one_episode_and_its_name():
    n = N.read("Lost/Season 1/Lost - S01E01-E02 - Pilot.mkv", "shows", "tv", NOW)
    assert (n.episode, n.last_episode, n.episode_title) == (1, 2, "Pilot")
    assert N.read("Lost.S01E01E02.1080p.mkv", "shows", "", NOW).last_episode == 2
    assert N.read("Lost.S01E01-1080p.mkv", "shows", "", NOW).last_episode is None
    assert N.read("Lost.S01E03.Tabula.Rasa.720p.mkv", "shows", "", NOW).episode_title == "Tabula Rasa"


def test_ids_in_the_name():
    assert N.read("Dune (2024) {tmdb-693134}/Dune.mkv", "movies", "", NOW).ids == (("tmdb", "693134"),)
    assert N.read("Dark [tvdbid-334824]/Season 1/Dark S01E01.mkv", "shows", "", NOW).ids == (("tvdb", "334824"),)


def test_the_show_folder_itself_was_picked():
    assert ep("Season 1/03.mkv", root="Dark (2017)") == ("Dark", 2017, 1, 3)


def test_the_year_is_filled_in_when_there_is_only_one():
    a, b = N.read("Tulsa King (2022)/Tulsa.King.S01E01.mkv", "shows", "", NOW), N.read("Tulsa.King.S01E02.mkv", "shows", "", NOW)
    assert [n.year for n in N.one_year([a, b])] == [2022, 2022]
    c = N.read("Tulsa.King.1999.S01E02.mkv", "shows", "", NOW)
    assert [n.year for n in N.one_year([a, b, c])] == [2022, None, 1999]


def test_what_is_skipped():
    assert N.skip_dir("@eaDir", False) and N.skip_dir(".Trash-1000", False) and N.skip_dir("Extras", True)
    assert not N.skip_dir("Extras", False)  # a show by that name
    assert N.skip_file("sample") and N.skip_file("Heat-trailer") and N.skip_file("heat.1995.sample")
    assert not N.skip_file("The Sampler") and not N.skip_file("Trailer Park Boys S01E01")


def test_spellings_of_one_title():
    assert N.norm("Mission: Impossible") == N.norm("mission.impossible") and N.norm("Grey's Anatomy") == N.norm("Greys Anatomy")
