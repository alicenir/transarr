"""A better copy of the video arrives: our subtitle is checked against its sound, and moved when asked to."""
import asyncio

from sqlalchemy import select

from app.models import LogEntry
from app.services import sync
from app.services.bulk import Scope
from app.services.sync import Timing
from app.services.upgrade import belongs

from .test_bulk import _library, _settle


def test_belongs_to_the_video():
    assert belongs("/m/A/A.he.srt", "/m/A/A.mkv")
    assert not belongs("/m/A/A.he.srt", "/m/A/A.2160p.mkv")
    assert not belongs("/m/A/A.he.srt", None)


async def _translated(services, world):
    await _library(services, world, movies="A", episodes=0)
    await services.bulk.start(Scope(all_missing=True), "scene")
    services.translator.start()
    await _settle(services)
    return services.media / "movies" / "A"


def _upgrade(folder) -> None:
    (folder / "A.mkv").write_bytes(b"\x1aE\xdf\xa3 a better copy of the fake mkv")


async def _drain(services) -> None:
    for _ in range(200):
        w = services.upgrades._worker
        if w is None or w.done():
            return
        await asyncio.sleep(0.02)


def _first_start(folder) -> str:
    return (folder / "A.he.srt").read_text(encoding="utf-8-sig").split("\n")[1].split(" --> ")[0]


async def test_off_by_default(services, world, monkeypatch):
    folder = await _translated(services, world)
    called = []
    monkeypatch.setattr(sync, "check", lambda *a: called.append(a))
    _upgrade(folder)
    await services.library.sync_movies()
    await _drain(services)
    assert called == []


async def test_fix_moves_the_lines(services, world, monkeypatch):
    folder = await _translated(services, world)
    before = _first_start(folder)
    await services.store.update({"upgrade_check": "fix"})

    async def late(video, lines):
        assert video.endswith("A.mkv")
        return Timing("off", offset_ms=2000)

    monkeypatch.setattr(sync, "check", late)
    await services.library.sync_movies()  # nothing changed yet: no check
    await _drain(services)
    assert _first_start(folder) == before

    _upgrade(folder)
    await services.library.sync_movies()
    await _drain(services)
    assert before == "00:00:04,000" and _first_start(folder) == "00:00:06,000"
    async with services.sessionmaker() as s:
        notes = [e.title for e in (await s.execute(select(LogEntry).where(LogEntry.source == "library"))).scalars()]
    assert any("needed new timing" in t for t in notes)


async def test_check_only_reports(services, world, monkeypatch):
    folder = await _translated(services, world)
    before = _first_start(folder)
    await services.store.update({"upgrade_check": "check"})

    async def late(video, lines):
        return Timing("off", offset_ms=2000)

    monkeypatch.setattr(sync, "check", late)
    _upgrade(folder)
    await services.library.sync_movies()
    await _drain(services)
    assert _first_start(folder) == before
    async with services.sessionmaker() as s:
        bad = (await s.execute(select(LogEntry).where(LogEntry.failure.is_(True)))).scalars().one()
    assert "doesn't fit the new video" in bad.title and bad.action == "check" and bad.action_ref


async def test_a_file_someone_changed_is_left_alone(services, world, monkeypatch):
    folder = await _translated(services, world)
    await services.store.update({"upgrade_check": "fix"})
    (folder / "A.he.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nmine\n", encoding="utf-8")
    called = []

    async def spy(video, lines):
        called.append(video)
        return Timing("off", offset_ms=2000)

    monkeypatch.setattr(sync, "check", spy)
    _upgrade(folder)
    await services.library.sync_movies()
    await _drain(services)
    assert called == [] and "mine" in (folder / "A.he.srt").read_text(encoding="utf-8")
