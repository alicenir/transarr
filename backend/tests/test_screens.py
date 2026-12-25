"""The Hebrew screen, the poster wall, video frames and saving finished subtitles again."""
import asyncio
import shutil
import subprocess

import httpx
import pytest
from sqlalchemy import select

from app.main import create_app
from app.models import Movie, TranslationRequest
from app.services import screens
from app.services.rtl_formatter import strip_bidi

from .conftest import SRT_EN, make_video

SRT_HE = "".join(
    f"{i}\n00:00:{i:02d},000 --> 00:00:{i:02d},900\nאנחנו הולכים הביתה עכשיו, בוא איתנו\n\n" for i in range(1, 9)
)

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is not installed")


@pytest.fixture
async def client(services, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "media_dir", services.media)
    app = create_app()
    app.state.services = services
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


@pytest.mark.parametrize("players,mode,problem", [
    ([], None, None),
    ([("TV", "perfect"), ("Phone", "perfect")], "strong", None),
    ([("TV", "jumped")], "flipped", None),
    ([("TV", "boxes")], "plain", None),
    ([("TV", "boxes_jumped"), ("Old TV", "jumped")], "flipped", None),
    ([("TV", "boxes"), ("Phone", "perfect")], "plain", "recheck"),
    ([("TV", "jumped"), ("Phone", "perfect")], "strong", "conflict"),
    ([("TV", "jumped"), ("Phone", "boxes")], "plain", "conflict"),
])
def test_marks_follow_the_players(players, mode, problem):
    a = screens.advise(players)
    assert (a and a["mode"]) == mode and (a and a["problem"]) == problem


async def test_players_change_what_is_written(client, services):
    r = (await client.post("/api/screens/players", json={"name": "Living room TV", "result": "boxes"})).json()
    assert r["mode"] == "plain" == services.store["rtl_mode"]
    assert (await client.post("/api/screens/players", json={"name": "living room tv"})).status_code == 409
    pid = r["players"][0]["id"]
    r = (await client.put(f"/api/screens/players/{pid}", json={"name": "Living room TV", "result": "perfect"})).json()
    assert r["mode"] == "strong"
    await client.post("/api/screens/players", json={"name": "iPhone"})  # not tested yet: changes nothing
    o = (await client.get("/api/screens")).json()
    assert [p["result"] for p in o["players"]] == ["perfect", None] and o["rtl_targets"] == ["he"]
    assert all(strip_bidi("".join(t["ours"])) == "".join(t["plain"]) for t in o["tricky"])
    assert set(map(len, o["wraps"].values())) <= {1, 2} and len(o["wraps"]) == 23
    assert (await client.delete(f"/api/screens/players/{pid}")).json()["advice"] is None


@needs_ffmpeg
async def test_clip_goes_next_to_the_movies_and_leaves_no_trace(client, services, world, monkeypatch):
    monkeypatch.setattr(screens, "CLIP_SECONDS", 2)
    make_video(services.media / "movies" / "A", "A", {"en": SRT_EN})
    world.add_movie(1, "A", "/movies/A/A.mkv")
    await services.library.sync_movies()
    old = services.media / "movies" / "TransAI Hebrew test"  # made while the app had its other name
    old.mkdir()
    for ext in ("mp4", "he.srt"):
        (old / f"{old.name}.{ext}").write_text("old")
    r = (await client.post("/api/screens/clip")).json()
    assert not old.exists()
    folder = services.media / "movies" / "TransArr Hebrew test"
    assert r["ready"] and {f.name for f in folder.iterdir()} == {"TransArr Hebrew test.mp4", "TransArr Hebrew test.he.srt"}
    assert "\u202b" in (folder / "TransArr Hebrew test.he.srt").read_text(encoding="utf-8")
    assert (await client.get("/api/screens/clip/subtitle")).status_code == 200
    assert (await client.get("/api/screens/clip/video")).headers["content-type"] == "video/mp4"
    (folder / "mine.txt").write_text("keep")
    await client.delete("/api/screens/clip")
    assert [f.name for f in folder.iterdir()] == ["mine.txt"]


async def test_wall_says_one_thing_per_title(client, services, world):
    for i, (name, subs) in enumerate({"The Need": {"en": SRT_EN}, "Ready": {"en": SRT_EN, "he": SRT_HE}, "Wrong": {"en": SRT_EN, "he": SRT_EN},
                                      "Nothing": {}}.items(), start=1):
        make_video(services.media / "movies" / name, name, subs)
        world.add_movie(i, name, f"/movies/{name}/{name}.mkv")
    make_video(services.media / "tv" / "Show" / "Season 01", "Show - S01E01", {"en": SRT_EN})
    make_video(services.media / "tv" / "Show" / "Season 01", "Show - S01E02", {"en": SRT_EN})
    world.add_series(5, "Show", "/tv/Show", [(1, 1, "/tv/Show/Season 01/Show - S01E01.mkv"), (1, 2, "/tv/Show/Season 01/Show - S01E02.mkv")])
    await services.library.sync_movies()
    await services.library.sync_shows()
    w = (await client.get("/api/library/wall")).json()
    states = {i["title"]: i["state"] for i in w["items"]}
    assert states["Wrong"] == "wrong" and states["Ready"] == "ready"
    assert states["The Need"] == "need" and states["Nothing"] == "none" and states["Show"] == "need"
    assert w["need"] == {"movies": 1, "episodes": 2} and w["total"] == 6
    est = (await client.post("/api/bulk/estimate", json={"all_missing": True})).json()
    assert est["titles"] == w["need"]["movies"] + w["need"]["episodes"]  # both screens tell the same number
    assert [i["title"] for i in w["items"]] == sorted(states, key=lambda n: n.removeprefix("The "))


async def test_saving_again_uses_the_new_layout_and_respects_other_files(client, services, world):
    for i, name in enumerate(("A", "B"), start=1):
        make_video(services.media / "movies" / name, name, {"en": SRT_EN})
        world.add_movie(i, name, f"/movies/{name}/{name}.mkv")
    await services.library.sync_movies()
    async with services.sessionmaker() as s:
        ids = list((await s.execute(select(Movie.id))).scalars())
    for mid in ids:
        await services.automation.queue_movie(mid, "manual", respect_rules=False)
    async with services.sessionmaker() as s:
        rids = list((await s.execute(select(TranslationRequest.id))).scalars())
    for rid in rids:
        await services.translator.run(rid)
    a, b = (services.media / "movies" / n / f"{n}.he.srt" for n in "AB")
    assert "\u202b" in a.read_text(encoding="utf-8")
    b.write_text("someone else's work", encoding="utf-8")
    await services.store.update({"rtl_mode": "plain"})
    services.tasks.run_now("rewrite")
    while services.tasks.is_running("rewrite"):
        await asyncio.sleep(0.01)
    assert "\u202b" not in a.read_text(encoding="utf-8") and b.read_text(encoding="utf-8") == "someone else's work"
    last = next(t for t in await services.tasks.describe() if t["name"] == "rewrite")["last_message"]
    assert last == "1 subtitle saved with the current layout, 1 file changed by someone else left alone"


@needs_ffmpeg
async def test_frame_from_the_video(client, services, tmp_path):
    video = tmp_path / "real.mkv"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:d=2", str(video)], check=True)
    async with services.sessionmaker() as s:
        for path in (str(video), str(tmp_path / "gone.mkv")):
            s.add(TranslationRequest(media_type="movie", title="x", source_path="x", output_path=path + ".srt", target_lang="he", video_path=path))
        await s.commit()
        good, gone = (await s.execute(select(TranslationRequest.id).order_by(TranslationRequest.id))).scalars()
    r = await client.get(f"/api/requests/{good}/frame?at=1000")
    assert r.status_code == 200 and r.content[:2] == b"\xff\xd8"
    assert (await client.get(f"/api/requests/{gone}/frame?at=1000")).status_code == 404


async def test_providers_come_with_prices(client):
    for p in (await client.get("/api/services/providers")).json():
        assert set(p["prices"]) == set(p["models"]) and (p["default_model"] in p["models"] or p["id"] == "openai_compat")
