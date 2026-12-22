"""The monthly budget: off by default, warns once, holds back automatic work, pauses the queue when asked to."""
import json
from datetime import datetime

from sqlalchemy import select

from app.models import LogEntry, StatDaily, TaskState
from app.services.budget import Budget, month_key

from .conftest import SRT_EN, make_video


async def _spend(services, usd: float) -> None:
    day = datetime.now().astimezone().strftime("%Y-%m-%d")
    async with services.sessionmaker() as s:
        row = await s.get(StatDaily, day) or StatDaily(date=day, files=0, lines=0, characters=0, cost_usd=0.0)
        row.cost_usd += usd
        s.add(row)
        await s.commit()


def test_what_a_spent_budget_holds_back():
    over = Budget(True, 10, 10.5, 80, "automatic")
    assert over.over and over.near
    assert over.blocks("automation") and over.blocks("webhook")
    assert not over.blocks("manual") and not over.blocks("bulk")
    assert Budget(True, 10, 10.5, 80, "everything").blocks("manual")
    assert not Budget(False, 10, 99, 80, "everything").blocks("automation")
    near = Budget(True, 10, 8, 80, "automatic")
    assert near.near and not near.over and not near.blocks("automation")


async def test_off_by_default_and_hidden(services, client):
    assert services.store["budget_enabled"] is False
    await _spend(services, 500)
    assert await services.budget.allows("automation")
    assert (await client.get("/api/status")).json()["budget"] is None


async def test_spent_budget_stops_automation_but_not_you(services, world, client):
    make_video(services.media / "movies" / "A", "A", {"en": SRT_EN})
    world.add_movie(1, "A", "/movies/A/A.mkv")
    await services.library.sync_movies()
    await services.store.update({"budget_enabled": True, "budget_usd": 5.0})
    await _spend(services, 5.2)

    st = (await client.get("/api/status")).json()["budget"]
    assert st["over"] and st["spent"] == 5.2 and st["limit"] == 5.0 and st["month"] == month_key()

    summary = await services.automation.run()
    assert summary.queued == 0 and summary.skipped == {"monthly budget reached": 1}
    d = await services.automation.queue_movie(1, "webhook")
    assert d.reason == "monthly budget reached" and not d.specs
    d = await services.automation.queue_movie(1, "manual", respect_rules=False)
    assert d.specs  # what you start yourself still goes


async def test_warns_once_then_reports_and_pauses(services):
    await services.store.update({"budget_enabled": True, "budget_usd": 10.0, "budget_warn_pct": 80, "budget_stops": "everything"})
    warned = []
    services.budget.warn = warned.append

    await _spend(services, 8.5)
    await services.budget.after_spend()
    await services.budget.after_spend()
    assert len(warned) == 1 and round(warned[0].pct) == 85
    assert not services.translator.paused

    await _spend(services, 2.0)
    await services.budget.after_spend()
    await services.budget.after_spend()
    assert services.translator.paused and len(warned) == 1
    async with services.sessionmaker() as s:
        logs = list((await s.execute(select(LogEntry).where(LogEntry.source == "budget"))).scalars())
        assert len(logs) == 1 and logs[0].failure and "$10.00" in logs[0].title

    # the same month: still paused; a new month: running again
    assert await services.budget.new_month() is None and services.translator.paused
    async with services.sessionmaker() as s:
        row = await s.get(TaskState, "budget")
        st = json.loads(row.cursor_json)
        st["paused"] = "2000-01"
        row.cursor_json = json.dumps(st)
        await s.commit()
    assert await services.budget.new_month() == "queue resumed for the new month"
    assert not services.translator.paused


async def test_a_pause_you_made_is_left_alone(services):
    await services.store.update({"budget_enabled": True, "budget_usd": 1.0, "budget_stops": "everything"})
    await services.translator.pause()
    await _spend(services, 2.0)
    await services.budget.after_spend()
    async with services.sessionmaker() as s:
        st = json.loads((await s.get(TaskState, "budget")).cursor_json)
    assert "paused" not in st  # the queue was already paused by you, so a new month won't start it


async def test_warning_message_wording(services):
    m = await services.notifier.budget_message(Budget(True, 20, 16.4, 80, "automatic"))
    assert "82% of your $20.00 budget" in m.headline and "automatic translation waits" in m.headline
    assert ("Spent", "$16.40") in m.facts
