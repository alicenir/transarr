"""The Stats page: library coverage, activity per period, models, and the tally that outlives history."""
from sqlalchemy import delete, func, select

from app.models import StatTally
from app.services import stats
from app.services.bulk import Scope

from .conftest import SRT_EN, make_video
from .test_bulk import HE, _library, _settle, client  # noqa: F401


async def test_dashboard_counts_the_library_and_the_work(services, world, client):  # noqa: F811
    await _library(services, world, movies="A", episodes=2)
    make_video(services.media / "movies" / "B", "B", {"en": SRT_EN, "he": HE})
    world.add_movie(2, "B", "/movies/B/B.mkv")
    make_video(services.media / "movies" / "C", "C", None)
    world.add_movie(3, "C", "/movies/C/C.mkv")
    await services.library.sync_movies()

    empty = (await client.get("/api/dashboard?days=7")).json()
    assert empty["coverage"]["movies"] == {"total": 3, "ours": 0, "theirs": 1, "missing": 1, "cant": 1}
    assert empty["totals"]["titles"] == 0 and len(empty["series"]) == 7 and empty["unit"] == "day"

    await services.bulk.start(Scope(all_missing=True), "scene")
    services.translator.start()
    await _settle(services)
    d = (await client.get("/api/dashboard?days=30")).json()
    assert d["coverage"]["movies"] == {"total": 3, "ours": 1, "theirs": 1, "missing": 0, "cant": 1}
    assert d["coverage"]["episodes"] == {"total": 2, "ours": 2, "theirs": 0, "missing": 0, "cant": 0}
    assert d["totals"]["titles"] == 3 and d["totals"]["lines"] > 0
    assert d["previous"] == {"titles": 0, "lines": 0, "characters": 0, "cost_usd": 0.0}
    assert len(d["series"]) == 30 and d["series"][-1]["titles"] == 3
    assert [m["titles"] for m in d["models"]] == [3] and d["triggers"] == {"bulk": 3}
    assert d["quality"]["titles"] == 3 and d["quality"]["lines"] == d["totals"]["lines"]
    assert {r["title"] for r in d["recent"]} >= {"A (2020)"} and all("poster_url" in r for r in d["recent"])
    he = next(x for x in d["languages"] if x["lang"] == "he")
    assert he == {"lang": "he", "files": 4, "ours": 3}

    year = (await client.get("/api/dashboard?days=365")).json()
    assert year["unit"] == "week" and year["series"][-1]["titles"] == 3
    ever = (await client.get("/api/dashboard?days=0")).json()
    assert ever["unit"] == "month" and ever["previous"] is None and ever["totals"]["titles"] == 3
    assert (await client.get("/api/dashboard?days=12")).json()["days"] == 30  # only the offered periods


async def test_the_tally_is_filled_once_from_history(services, world):
    await _library(services, world, movies="AB", episodes=0)
    await services.bulk.start(Scope(all_missing=True), "scene")
    services.translator.start()
    await _settle(services)
    async with services.sessionmaker() as s:
        await s.execute(delete(StatTally))
        await s.commit()
        assert await stats.backfill(s) == 2
        assert (await s.execute(select(func.sum(StatTally.files)))).scalar() == 2
        assert await stats.backfill(s) == 0  # already there: never counted twice
