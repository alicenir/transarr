"""Lines in a third language: en.forced.srt becomes he.forced.srt, only when switched on."""
from app.services.parser import derive_output_path, parse_sidecar_name

from .conftest import SRT_EN, make_video
from .test_bulk import HE

FORCED_EN = "1\n00:00:10,000 --> 00:00:12,000\nWhere is the train station?\n\n2\n00:00:20,000 --> 00:00:22,000\nI don't speak English.\n"


def test_forced_files_are_named_like_players_expect():
    assert derive_output_path("/m/A.en.forced.srt", "he", None, ".srt", "/m/A.mkv", forced=True).name == "A.he.forced.srt"
    assert derive_output_path("/m/A.en.srt", "he", "ai", ".srt", "/m/A.mkv", forced=True).name == "A.he.forced.ai.srt"
    assert parse_sidecar_name("A.he.forced.srt", "A").caption == "forced"


async def _movie(services, world, subs):
    make_video(services.media / "movies" / "A", "A", subs)
    world.add_movie(1, "A", "/movies/A/A.mkv")
    await services.library.sync_movies()


async def _decide(services):
    return await services.automation.queue_movie(1, "manual")


async def test_off_by_default(services, world):
    await _movie(services, world, {"en": SRT_EN, "en.forced": FORCED_EN})
    d = await _decide(services)
    assert [s.source_caption for s in d.specs] == ["none"]


async def test_both_files_when_on(services, world):
    await services.store.update({"forced_enabled": True})
    await _movie(services, world, {"en": SRT_EN, "en.forced": FORCED_EN})
    d = await _decide(services)
    assert sorted(s.source_caption for s in d.specs) == ["forced", "none"]
    forced = next(s for s in d.specs if s.source_caption == "forced")
    assert forced.source_path.endswith("A.en.forced.srt")


async def test_only_the_forced_one_when_hebrew_is_there(services, world):
    await services.store.update({"forced_enabled": True})
    await _movie(services, world, {"en": SRT_EN, "en.forced": FORCED_EN, "he": HE})
    d = await _decide(services)
    assert [s.source_caption for s in d.specs] == ["forced"]


async def test_nothing_when_both_are_there(services, world):
    await services.store.update({"forced_enabled": True})
    await _movie(services, world, {"en": SRT_EN, "en.forced": FORCED_EN, "he": HE, "he.forced": HE})
    d = await _decide(services)
    assert not d.specs and d.reason == "already translated"


async def test_written_as_he_forced(services, world):
    import asyncio

    await services.store.update({"forced_enabled": True})
    await _movie(services, world, {"en": SRT_EN, "en.forced": FORCED_EN, "he": HE})
    await services.automation.queue_movie(1, "manual")
    services.translator.start()
    out = services.media / "movies" / "A" / "A.he.forced.srt"
    for _ in range(300):
        if out.exists():
            break
        await asyncio.sleep(0.03)
    assert out.exists() and out.read_text(encoding="utf-8-sig").count("-->") == 2
