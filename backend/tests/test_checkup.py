"""The check of the translated subtitles that are already in the library."""
import pytest

from app.services import checkup, sync
from app.services.rtl_formatter import repair_srt

from .conftest import SRT_EN, make_video
from .test_again import BACKWARDS, _srt

BAD = _srt([a for a, _ in BACKWARDS])
PLAIN = _srt([b for _, b in BACKWARDS])
GOOD = repair_srt(PLAIN, "strong")
OFF = {"offset_ms": 2000, "speed": 1.0, "score": 9.0, "start_ms": 2000, "end_ms": 2000}


async def _films(services, world, **he):
    out = {}
    for i, (name, text) in enumerate(he.items(), start=1):
        folder = services.media / "movies" / name
        make_video(folder, name, {"en": SRT_EN, "he": text})
        world.add_movie(i, name, f"/movies/{name}/{name}.mkv")
        out[name] = folder / f"{name}.he.srt"
    await services.library.sync_movies()
    return out


async def _list(client):
    return {f["title"].split(" (")[0]: f for f in (await client.get("/api/checkup")).json()["files"]}


def test_what_the_direction_of_a_file_is():
    lines = [b for _, b in BACKWARDS]
    assert checkup.direction([a for a, _ in BACKWARDS]) == "backwards"
    assert checkup.direction(lines) == "unmarked"
    assert checkup.direction([x for x in GOOD.split("\n") if "-->" not in x]) == "ok"
    assert checkup.direction(["שלום", "מה נשמע"]) == "ok"  # nothing that could end up on the wrong side


async def test_finds_and_fixes_only_what_is_wrong(services, world, client):
    he = await _films(services, world, A=BAD, B=PLAIN, C=GOOD)
    assert await services.checkup.run() == "3 new or changed files read, 1 to fix, 1 new"
    found = await _list(client)
    assert list(found) == ["A"] and found["A"]["problem"] == "backwards" and found["A"]["fixable"]
    assert (await services.checkup.run()).startswith("0 new")
    others = he["B"].read_bytes(), he["C"].read_bytes()
    r = await client.post("/api/checkup/fix", json={"paths": [str(p) for p in he.values()]})
    assert r.json() == {"fixed": 1, "failed": 0, "busy": 0}
    assert he["A"].read_text("utf-8") == GOOD and (he["B"].read_bytes(), he["C"].read_bytes()) == others
    assert await _list(client) == {}
    assert [k["action"] for k in (await client.get("/api/kept")).json()["files"]] == ["changed"]  # can be put back


async def test_episodes_too(services, world, client):
    folder = services.media / "tv" / "Show"
    for n in (1, 2, 3):
        make_video(folder, f"Show.S01E0{n}", {"en": SRT_EN, "he": GOOD if n == 2 else BAD})
    world.add_series(9, "Show", "/tv/Show", [(1, n, f"/tv/Show/Show.S01E0{n}.mkv") for n in (1, 2, 3)])
    await services.library.sync_shows()
    await services.checkup.run()
    found = (await client.get("/api/checkup")).json()["files"]
    assert ["S01E01" in found[0]["title"], "S01E03" in found[1]["title"], len(found)] == [True, True, 2]
    assert found[0]["show_id"] == (await client.get("/api/shows")).json()["items"][0]["id"]
    r = await client.post("/api/checkup/fix", json={"paths": [f["path"] for f in found]})
    assert r.json()["fixed"] == 2 and (folder / "Show.S01E03.he.srt").read_text("utf-8") == GOOD


async def test_files_without_marks_are_listed_when_asked(services, world, client):
    he = await _films(services, world, B=PLAIN)
    await services.checkup.run()
    assert await _list(client) == {}
    await services.store.update({"checkup_marks": True})
    assert (await _list(client))["B"]["problem"] == "unmarked"
    await client.post("/api/checkup/fix", json={"paths": [str(he["B"])]})
    assert he["B"].read_text("utf-8") == GOOD and await _list(client) == {}


async def test_a_file_that_is_fine_stays_off_the_list_until_it_changes(services, world, client):
    he = await _films(services, world, A=BAD)
    await services.checkup.run()
    assert (await client.post("/api/checkup/dismiss", json={"path": str(he["A"])})).status_code == 200
    await services.checkup.run()
    assert await _list(client) == {}
    he["A"].write_text(BAD + "\n", "utf-8")
    await services.checkup.run()
    assert list(await _list(client)) == ["A"]
    he["A"].write_text(BAD + "\n\n", "utf-8")  # another file since we looked: not touched blindly
    r = await client.post("/api/checkup/fix", json={"paths": [str(he["A"])]})
    assert r.json()["failed"] == 1
    he["A"].unlink()
    await services.library.rescan(movie_id=1)
    await services.checkup.run()
    assert (await client.get("/api/checkup")).json()["checked"] == 0


async def test_timing_is_only_compared_when_switched_on(services, world, client, monkeypatch):
    asked = []
    answers = {"A": sync.Timing("off", **OFF), "B": sync.Timing("cut"), "C": sync.Timing("ok")}

    async def check(video, lines):
        asked.append(video)
        return answers[video[-5]]

    monkeypatch.setattr(sync, "check", check)
    monkeypatch.setattr(checkup, "TIMING_PER_RUN", 2)
    he = await _films(services, world, A=GOOD, B=GOOD, C=GOOD)
    await services.checkup.run()
    assert not asked
    await services.store.update({"checkup_timing": True})
    assert "2 compared with the sound, 1 to go" in await services.checkup.run()
    await services.checkup.run()
    await services.checkup.run()
    assert len(asked) == 3
    found = await _list(client)
    assert found["A"]["fixable"] and "too early" in found["A"]["text"] and not found["B"]["fixable"] and "C" not in found
    r = await client.post("/api/checkup/fix", json={"paths": [str(he["A"]), str(he["B"])]})
    assert r.json()["fixed"] == 1
    assert he["A"].read_text("utf-8").split("\n")[1] == "00:00:03,000 --> 00:00:03,900"
    assert he["B"].read_text("utf-8") == GOOD and list(await _list(client)) == ["B"]


async def test_not_while_the_title_is_being_translated(services, world, client):
    he = await _films(services, world, A=BAD)
    await services.checkup.run()
    await client.post("/api/movies/1/translate", json={"target_lang": "he", "overwrite": True})
    r = await client.post("/api/checkup/fix", json={"paths": [str(he["A"])]})
    assert r.json()["busy"] == 1 and he["A"].read_text("utf-8") == BAD


@pytest.mark.parametrize("mode", ["flipped"])
async def test_backwards_is_right_for_players_that_need_it(services, world, client, mode):
    await _films(services, world, A=BAD)
    await services.store.update({"rtl_mode": mode, "checkup_marks": True})
    await services.checkup.run()
    assert await _list(client) == {}
