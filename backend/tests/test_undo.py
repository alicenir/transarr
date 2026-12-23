"""Putting back a subtitle file that was replaced, changed or deleted."""
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.models import KeptFile, TranslationRequest
from app.services import files, sync, undo

from .conftest import SRT_EN, make_video
from .test_again import BACKWARDS, _srt

HUMAN = _srt([b for _, b in BACKWARDS])


async def _movie(services, world, he=HUMAN):
    folder = services.media / "movies" / "A"
    make_video(folder, "A", {"en": SRT_EN, "he": he})
    world.add_movie(1, "A", "/movies/A/A.mkv")
    await services.library.sync_movies()
    return folder / "A.he.srt"


def _copies():
    return list(undo.folder().iterdir()) if undo.folder().exists() else []


async def _ours(services, path):
    async with services.sessionmaker() as s:
        return not await files.is_foreign(s, str(path))


async def test_a_deleted_file_comes_back_as_it_was(services, world, client):
    he = await _movie(services, world)
    before, there = he.read_bytes(), len(_copies())
    r = await client.post("/api/movies/1/delete-subtitle", json={"path": str(he)})
    assert not he.exists() and r.json()["kept_id"]
    (kept,) = (await client.get("/api/kept", params={"movie_id": 1})).json()["files"]
    assert kept["action"] == "deleted" and kept["file"] == "A.he.srt" and not kept["by_us"]
    assert (await client.post(f"/api/kept/{kept['id']}/put-back")).json()["ok"]
    assert he.read_bytes() == before and not await _ours(services, he)
    assert (await client.get("/api/kept")).json()["files"] == [] and len(_copies()) == there
    assert (await client.get("/api/movies/1")).json()["targets"]["he"]["state"] == "have"
    assert (await client.post(f"/api/kept/{kept['id']}/put-back")).status_code == 404


async def test_a_fixed_file_can_go_back_and_forth(services, world, client):
    he = await _movie(services, world, _srt([a for a, _ in BACKWARDS]))
    before = he.read_bytes()
    assert (await client.post("/api/movies/1/fix-direction")).json()["fixed"] == 1
    after = he.read_bytes()
    for want in (before, after):
        (kept,) = (await client.get("/api/kept")).json()["files"]
        await client.post(f"/api/kept/{kept['id']}/put-back")
        assert he.read_bytes() == want


async def test_a_persons_file_replaced_by_a_translation(services, world, client, sessionmaker_):
    he = await _movie(services, world)
    before = he.read_bytes()
    r = await client.post("/api/movies/1/translate", json={"target_lang": "he", "overwrite": True})
    assert r.json()["queued"] == 1
    async with sessionmaker_() as s:
        rid = (await s.execute(select(TranslationRequest.id))).scalar_one()
    assert (await services.translator.run(rid)).status == "completed"
    assert he.read_bytes() != before and await _ours(services, he)
    (kept,) = (await client.get("/api/kept")).json()["files"]
    assert kept["action"] == "replaced"
    await client.post(f"/api/kept/{kept['id']}/put-back")
    assert he.read_bytes() == before and not await _ours(services, he)
    (ours,) = (await client.get("/api/kept")).json()["files"]  # and the translation is kept in turn
    assert ours["by_us"]
    await client.post(f"/api/kept/{ours['id']}/put-back")
    assert await _ours(services, he)


async def test_nothing_is_deleted_when_the_copy_cannot_be_saved(services, world, client, monkeypatch):
    he = await _movie(services, world)

    def full(*_a):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(undo, "write_bytes", full)
    assert (await client.post("/api/movies/1/delete-subtitle", json={"path": str(he)})).status_code == 409
    assert he.exists()


async def test_switched_off_and_old_copies_go(services, world, client, sessionmaker_):
    he = await _movie(services, world)
    there = len(_copies())
    await services.store.update({"undo_enabled": False})
    text = he.read_text("utf-8")
    assert (await client.post("/api/movies/1/delete-subtitle", json={"path": str(he)})).json()["kept_id"] is None
    he.write_text(text, "utf-8")
    await services.library.rescan(movie_id=1)
    await services.store.update({"undo_enabled": True})
    await client.post("/api/movies/1/delete-subtitle", json={"path": str(he)})
    async with sessionmaker_() as s:
        assert await undo.prune(s, 30) == 0
        await s.execute(update(KeptFile).values(kept_at=undo.utcnow() - timedelta(days=31)))
        assert await undo.prune(s, 30) == 1
        await s.commit()
        assert not (await s.execute(select(KeptFile))).first()
    assert len(_copies()) == there


async def test_the_folder_is_gone(services, world, client):
    he = await _movie(services, world)
    r = await client.post("/api/movies/1/delete-subtitle", json={"path": str(he)})
    for f in he.parent.iterdir():
        f.unlink()
    he.parent.rmdir()
    back = await client.post(f"/api/kept/{r.json()['kept_id']}/put-back")
    assert back.status_code == 409 and "folder" in back.json()["detail"]
    assert not he.parent.exists()


def test_moving_the_times_of_a_file():
    text = "1\r\n00:00:01,000 --> 00:00:02,000\r\nא\r\n\r\n2\r\n01:00:00,500 --> 01:00:02,000 X1:1\r\nב\r\nג\r\n"
    new = sync.shift_srt(text, {"offset_ms": -2000, "speed": 1.0})
    assert new == "2\n00:59:58,500 --> 01:00:00,000 X1:1\nב\nג\n"
    assert sync.shift_srt(new, {"offset_ms": 0, "speed": 1.0}) == new
