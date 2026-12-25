"""Opening a title notices what was added or deleted in its folder outside TransArr."""
import shutil

from .conftest import SRT_EN
from .test_again import BACKWARDS, _srt
from .test_bulk import _library

HE = _srt([b for _, b in BACKWARDS])


async def _state(client, movie=1):
    return (await client.get(f"/api/movies/{movie}")).json()["targets"]["he"]["state"]


async def test_a_file_deleted_or_added_elsewhere_is_noticed(services, world, client):
    await _library(services, world, "AB")
    he = services.media / "movies" / "A" / "A.he.srt"
    assert (await client.post("/api/movies/1/look")).json() == {"changed": 0}
    he.write_text(HE, "utf-8")
    assert (await client.post("/api/movies/1/look")).json() == {"changed": 1}
    assert await _state(client) == "have"
    he.write_text(SRT_EN * 2, "utf-8")  # the same name, but other content
    assert (await client.post("/api/movies/1/look")).json() == {"changed": 1}
    assert await _state(client) == "invalid"
    he.unlink()
    assert (await client.post("/api/movies/1/look")).json() == {"changed": 1}
    assert await _state(client) == "missing"
    assert (await client.post("/api/movies/1/look")).json() == {"changed": 0}


async def test_a_show_only_scans_the_episode_that_changed(services, world, client, monkeypatch):
    await _library(services, world, "", episodes=2)
    show = (await client.get("/api/shows")).json()["items"][0]["id"]
    (services.media / "tv" / "Show" / "Show.S01E02.he.srt").write_text(HE, "utf-8")
    (services.media / "tv" / "Show" / "Subs").mkdir()
    (services.media / "tv" / "Show" / "Subs" / "Show.S01E02.fr.srt").write_text(SRT_EN, "utf-8")
    scanned, real = [], services.library.rescan

    async def rescan(**kw):
        scanned.append(kw["episode_id"])
        await real(**kw)

    monkeypatch.setattr(services.library, "rescan", rescan)
    assert (await client.post(f"/api/shows/{show}/look")).json() == {"changed": 1}
    assert (await client.post(f"/api/shows/{show}/look")).json() == {"changed": 0}
    states = [e["targets"]["he"]["state"] for e in (await client.get(f"/api/shows/{show}")).json()["seasons"][0]["episodes"]]
    assert states == ["missing", "have"] and len(scanned) == 1


async def test_an_unreachable_folder_changes_nothing(services, world, client):
    await _library(services, world, "A")
    folder = services.media / "movies" / "A"
    (folder / "A.he.srt").write_text(HE, "utf-8")
    await client.post("/api/movies/1/look")
    shutil.move(folder, folder.with_name("away"))
    assert (await client.post("/api/movies/1/look")).json() == {"changed": 0}
    folder.mkdir()  # an empty mount point
    assert (await client.post("/api/movies/1/look")).json() == {"changed": 0}
    assert await _state(client) == "have"
