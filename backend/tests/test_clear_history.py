"""Clear history on the queue: finished, stopped and failed requests leave; files, ownership, stats and titles to check stay."""
from sqlalchemy import select, update

from app.models import StatDaily, TranslationRequest, WrittenFile
from app.services.bulk import Scope

from .test_bulk import _library, _settle


async def test_clear_history_keeps_files_stats_and_titles_to_check(services, world, client):
    await _library(services, world, movies="ABC", episodes=0)
    await services.bulk.start(Scope(all_missing=True), "quick")
    services.translator.start()
    await _settle(services)
    async with services.sessionmaker() as s:
        reqs = list((await s.execute(select(TranslationRequest).order_by(TranslationRequest.id))).scalars())
        await s.execute(update(TranslationRequest).where(TranslationRequest.id == reqs[0].id).values(status="needs_review"))
        await s.execute(update(TranslationRequest).where(TranslationRequest.id == reqs[1].id).values(status="failed"))
        await s.commit()
        written = len(list((await s.execute(select(WrittenFile))).scalars()))
        stats = sum(x.files for x in (await s.execute(select(StatDaily))).scalars())

    r = await client.post("/api/requests/clear", json={"statuses": ["completed", "cancelled", "failed"]})
    assert r.json()["removed"] == 2
    async with services.sessionmaker() as s:
        left = list((await s.execute(select(TranslationRequest))).scalars())
        assert [x.status for x in left] == ["needs_review"]
        assert len(list((await s.execute(select(WrittenFile))).scalars())) == written == 3
        assert sum(x.files for x in (await s.execute(select(StatDaily))).scalars()) == stats
    assert all((services.media / "movies" / n / f"{n}.he.srt").exists() for n in "ABC")
    assert (await client.get("/api/queue")).json()["finished"][0]["status"] == "needs_review"
