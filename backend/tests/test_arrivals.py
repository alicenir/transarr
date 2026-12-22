"""A subtitle made by a person turns up after ours: found, reported, and settled the way the person chooses."""
import asyncio

from sqlalchemy import select

from app.config import get_settings
from app.models import HumanArrival, LogEntry, WrittenFile
from app.services.arrivals import kept_share
from app.services.bulk import Scope
from app.services.files import file_sha

from .test_bulk import _library, _settle

HUMAN = (
    "1\n00:00:04,000 --> 00:00:06,900\nזה משפט שתורגם בידי אדם ולא בידי מכונה\n\n"
    "2\n00:00:08,000 --> 00:00:10,900\nומשפט נוסף שתורגם בידי אדם, כדי שיהיה ברור\n\n"
    "3\n00:00:12,000 --> 00:00:14,900\nושורה שלישית בעברית פשוטה לגמרי\n"
)


def test_an_edit_keeps_most_lines():
    ours = ["שלום", "מה שלומך", "להתראות", "תודה"]
    assert kept_share(ours, ["\u202bשלום\u202c", "מה שלומך", "להתראות", "תודה רבה"]) == 0.75
    assert kept_share(ours, ["משהו אחר לגמרי"]) == 0.0


async def _translated(services, world, mode="ask"):
    await services.store.update({"human_arrival": mode})
    await _library(services, world, movies="A", episodes=0)
    await services.bulk.start(Scope(all_missing=True), "scene")
    services.translator.start()
    await _settle(services)
    await asyncio.sleep(0.05)
    return services.media / "movies" / "A"


async def _arrivals(services):
    async with services.sessionmaker() as s:
        return list((await s.execute(select(HumanArrival))).scalars())


async def test_off_by_default(services, world):
    folder = await _translated(services, world, mode="off")
    (folder / "A.he.hi.srt").write_text(HUMAN, encoding="utf-8")
    await services.library.sync_movies()
    assert await _arrivals(services) == []


async def test_next_to_ours_then_keep_theirs(services, world, client):
    folder = await _translated(services, world)
    (folder / "A.he.hi.srt").write_text(HUMAN, encoding="utf-8")
    await services.library.sync_movies()
    await services.library.sync_movies()  # found once, not twice
    (a,) = await _arrivals(services)
    assert not a.overwritten and a.their_path.endswith("A.he.hi.srt") and a.our_path.endswith("A.he.srt")
    async with services.sessionmaker() as s:
        bad = (await s.execute(select(LogEntry).where(LogEntry.failure.is_(True)))).scalars().one()
    assert bad.action == "title" and bad.action_ref == "movie/1" and "made by a person" in bad.title

    listed = (await client.get("/api/arrivals?movie_id=1")).json()
    assert [x["theirs"] for x in listed] == ["A.he.hi.srt"]
    assert (await client.post(f"/api/arrivals/{a.id}", json={"keep": "human"})).json()["keep"] == "human"
    assert not (folder / "A.he.srt").exists() and (folder / "A.he.hi.srt").exists()
    assert (await client.get("/api/arrivals?movie_id=1")).json() == []
    assert (await client.post(f"/api/arrivals/{a.id}", json={"keep": "ours"})).status_code == 404
    async with services.sessionmaker() as s:
        assert (await s.execute(select(LogEntry).where(LogEntry.failure.is_(True)))).scalars().one().resolved


async def test_saved_over_ours_then_keep_ours(services, world, client):
    folder = await _translated(services, world)
    (folder / "A.he.srt").write_text(HUMAN, encoding="utf-8")
    await services.library.sync_movies()
    (a,) = await _arrivals(services)
    assert a.overwritten and a.their_path == a.our_path
    assert (await client.post(f"/api/arrivals/{a.id}", json={"keep": "both"})).status_code == 400

    assert (await client.post(f"/api/arrivals/{a.id}", json={"keep": "ours"})).status_code == 200
    text = (folder / "A.he.srt").read_text(encoding="utf-8-sig")
    assert "בידי אדם" not in text and "-->" in text
    async with services.sessionmaker() as s:
        row = await s.get(WrittenFile, str(folder / "A.he.srt"))
        assert row.sha == file_sha(folder / "A.he.srt")
    aside = list((get_settings().config_dir / "set-aside").glob("*-A.he.srt"))
    assert any("בידי אדם" in p.read_text(encoding="utf-8") for p in aside)


async def test_an_edit_of_ours_is_not_an_arrival(services, world):
    folder = await _translated(services, world)
    path = folder / "A.he.srt"
    lines = path.read_text(encoding="utf-8-sig").split("\n")
    lines[2] = "שורה שתיקנתי בעצמי"
    path.write_text("\n".join(lines), encoding="utf-8")
    await services.library.sync_movies()
    assert await _arrivals(services) == []


async def test_keep_theirs_by_itself(services, world):
    folder = await _translated(services, world, mode="human")
    (folder / "A.he.srt").write_text(HUMAN, encoding="utf-8")
    await services.library.sync_movies()
    (a,) = await _arrivals(services)
    assert a.choice == "human" and "בידי אדם" in (folder / "A.he.srt").read_text(encoding="utf-8")
    async with services.sessionmaker() as s:
        assert await s.get(WrittenFile, str(folder / "A.he.srt")) is None
        assert not (await s.execute(select(LogEntry).where(LogEntry.failure.is_(True)))).scalars().all()
