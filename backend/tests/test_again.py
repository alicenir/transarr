"""Translate again, and putting the direction of a subtitle right without translating."""
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.models import TranslationLine, TranslationRequest, WrittenFile
from app.services import files
from app.services.bulk import Scope
from app.services.rtl_formatter import repair_srt, strip_bidi, typed_backwards

from .conftest import SRT_EN, make_video
from .test_bulk import _library, _settle

BACKWARDS = [
    ("?מה קורה, אח שלי", "מה קורה, אח שלי?"),
    ("?אני לא אח שלך, בסדר-", "-אני לא אח שלך, בסדר?"),
    ('"בפרק הקודם ב"פריסקו קינג', 'בפרק הקודם ב"פריסקו קינג"'),
    (".הכתובת היא 122565 רחוב הים", "הכתובת היא 122565 רחוב הים."),
    ("avi054 :המרה ותיקונים", "המרה ותיקונים: avi054"),
    ("<i>.תסתלק</i>", "<i>תסתלק.</i>"),
    (r"{\an8}?מי זה", r"{\an8}מי זה?"),
    ("אתן לך עצה אחת", "אתן לך עצה אחת"),
]


def _srt(lines: list[str]) -> str:
    return "\n".join(f"{i}\n00:00:{i:02d},000 --> 00:00:{i:02d},900\n{ln}\n" for i, ln in enumerate(lines, start=1))


@pytest.mark.parametrize("mode", ["strong", "standard", "plain", "flipped"])
def test_a_file_typed_backwards_is_put_right(mode):
    old = _srt(["\u200f\u202b" + a + "\u202c" for a, _ in BACKWARDS])
    new = repair_srt(old, mode)
    if mode != "flipped":
        assert strip_bidi(new) == _srt([b for _, b in BACKWARDS])
    assert repair_srt(new, mode) == new  # pressing it twice changes nothing
    assert [x for x in new.split("\n") if "-->" in x] == [x for x in old.split("\n") if "-->" in x]


def test_a_normal_file_keeps_its_words_and_punctuation():
    lines = ["- שלום.\n- מה שלומך?", "...ואז הלכנו הביתה,", "Only English.", "<font color=\"#fff\">שלום,</font> דוד."]
    new = repair_srt(_srt(lines))
    assert strip_bidi(new) == _srt(lines)
    assert not typed_backwards(["...ואז", "...ואז הלכנו", "...ושוב", "...ושוב"])


async def test_fix_the_direction_of_someone_elses_file(services, world, client):
    folder = services.media / "movies" / "A"
    make_video(folder, "A", {"en": SRT_EN, "he": _srt(["\u202b" + a + "\u202c" for a, _ in BACKWARDS])})
    world.add_movie(1, "A", "/movies/A/A.mkv")
    await services.library.sync_movies()
    r = await client.post("/api/movies/1/fix-direction")
    assert r.json() == {"ok": True, "fixed": 1}
    he = folder / "A.he.srt"
    assert strip_bidi(he.read_text("utf-8")) == _srt([b for _, b in BACKWARDS])
    async with services.sessionmaker() as s:
        assert (await s.execute(select(func.count(WrittenFile.path)))).scalar() == 0  # still not ours to delete or replace
        assert await files.is_foreign(s, str(he))
        assert (await s.execute(select(func.count(TranslationRequest.id)))).scalar() == 0
    assert (await client.post("/api/movies/1/fix-direction")).json()["fixed"] == 0
    he.unlink()
    assert (await client.post("/api/movies/1/fix-direction")).status_code == 404
    assert (await client.post("/api/movies/99/fix-direction")).status_code == 404


async def test_fix_the_direction_of_our_own_file_follows_the_setting(services, world, client):
    await _library(services, world, movies="", episodes=1)
    await services.bulk.start(Scope(all_missing=True), "quick")
    services.translator.start()
    await _settle(services)
    async with services.sessionmaker() as s:
        req = (await s.execute(select(TranslationRequest))).scalars().one()
    path, words = Path(req.output_path), strip_bidi(Path(req.output_path).read_text("utf-8"))
    assert (await client.post(f"/api/episodes/{req.episode_id}/fix-direction")).json()["fixed"] == 0
    await services.store.update({"rtl_mode": "plain"})
    assert (await client.post(f"/api/episodes/{req.episode_id}/fix-direction")).json()["fixed"] == 1
    assert path.read_text("utf-8") == words
    async with services.sessionmaker() as s:
        assert not await files.is_foreign(s, str(path))


async def test_translate_again_asks_the_service_again(services, world, client):
    await _library(services, world, movies="", episodes=1)
    await services.bulk.start(Scope(all_missing=True), "quick")
    services.translator.start()
    await _settle(services)

    async def cached() -> int:
        async with services.sessionmaker() as s:
            last = (await s.execute(select(func.max(TranslationRequest.id)))).scalar()
            q = select(func.count(TranslationLine.id)).where(TranslationLine.request_id == last, TranslationLine.cache_hit)
            return (await s.execute(q)).scalar() or 0

    async with services.sessionmaker() as s:
        eid = (await s.execute(select(TranslationRequest.episode_id))).scalar()
    body = {"target_lang": "he", "overwrite": True, "context_level": "quick"}
    assert (await client.post(f"/api/episodes/{eid}/translate", json=body)).json()["queued"] == 1
    await _idle(services)
    assert await cached() > 0
    assert (await client.post(f"/api/episodes/{eid}/translate", json={**body, "fresh": True})).json()["queued"] == 1
    await _idle(services)
    assert await cached() == 0


async def test_delete_the_translation_of_a_title(services, world, client):
    folder = services.media / "movies" / "T"
    make_video(folder, "T", {"en": SRT_EN, "he": _srt([b for _, b in BACKWARDS])})
    world.add_movie(7, "T", "/movies/T/T.mkv")
    await _library(services, world, movies="A", episodes=0)
    by = {m["title"]: m for m in (await client.get("/api/movies")).json()["items"]}
    theirs, ours = by["T"]["id"], by["A"]["id"]

    async def delete(mid: int, path: Path) -> int:
        return (await client.post(f"/api/movies/{mid}/delete-subtitle", json={"path": str(path)})).status_code

    assert await delete(theirs, folder / "T.en.srt") == 404  # the original is never deleted
    assert await delete(ours, folder / "T.he.srt") == 404  # not a file of that title
    assert await delete(theirs, folder / "T.he.srt") == 200
    assert not (folder / "T.he.srt").exists() and (folder / "T.en.srt").exists() and (folder / "T.mkv").exists()
    assert (await client.get(f"/api/movies/{theirs}")).json()["targets"]["he"]["state"] == "missing"

    await client.post(f"/api/movies/{ours}/translate", json={"target_lang": "he", "context_level": "quick"})
    async with services.sessionmaker() as s:
        out = Path((await s.execute(select(TranslationRequest.output_path))).scalar_one())
    out.write_text("x", "utf-8")
    await services.library.rescan(movie_id=ours, force=True)
    assert await delete(ours, out) in (404, 409)  # busy
    out.unlink()
    services.translator.start()
    await _idle(services)
    assert await delete(ours, out) == 200 and not out.exists()
    async with services.sessionmaker() as s:
        assert (await s.execute(select(func.count(TranslationRequest.id)))).scalar() == 0


async def _idle(services) -> None:
    import asyncio
    import time

    end = time.monotonic() + 10
    while time.monotonic() < end:
        async with services.sessionmaker() as s:
            states = set((await s.execute(select(TranslationRequest.status))).scalars())
        if states <= {"completed", "needs_review"} and not services.translator._running:
            return
        await asyncio.sleep(0.03)
    raise AssertionError(states)
