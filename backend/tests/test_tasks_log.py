"""Tasks and log: separate syncs, the guard against a wrong answer, leftovers, readable failures, old databases."""
import asyncio
import errno
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select, text

from app import db as dbmod
from app.main import create_app
from app.models import LogEntry, Movie, TranslationRequest, WrittenFile
from app.services import library
from app.services.journal import Problem, request_problem, service_problem

from .conftest import SRT_EN, make_video


@pytest.fixture
async def client(services):
    app = create_app()
    app.state.services = services
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


async def _run_task(services, name: str) -> dict:
    services.tasks.run_now(name)
    while services.tasks.is_running(name):
        await asyncio.sleep(0.01)
    return {t["name"]: t for t in await services.tasks.describe()}[name]


async def _translated(services, world, names: str) -> None:
    for i, name in enumerate(names, start=1):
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
        assert (await services.translator.run(rid)).status == "completed"


def _he(services, name: str) -> Path:
    return services.media / "movies" / name / f"{name}.he.srt"


# ============================================================================ sync
async def test_movies_and_shows_sync_apart(services, world, client):
    make_video(services.media / "movies" / "A", "A", {"en": SRT_EN})
    world.add_movie(1, "A", "/movies/A/A.mkv")
    t = await _run_task(services, "movies_sync")
    assert t["last_status"] == "ok" and t["last_message"] == "1 new"
    assert (await _run_task(services, "movies_sync"))["last_message"] == "nothing new, 1 movie"
    assert {x["name"]: x for x in await services.tasks.describe()}["shows_sync"]["last_run_at"] is None


async def test_no_schedule_means_only_when_asked(services):
    await services.store.update({"movies_schedule": "", "shows_schedule": "0 5 * * *"})
    services.tasks._compute_next()
    assert "movies_sync" not in services.tasks._next and "shows_sync" in services.tasks._next


async def test_vanished_library_is_not_removed_without_ok(services, world, client):
    for i in range(1, 31):
        world.add_movie(i, f"M{i}", f"/movies/M{i}/M{i}.mkv")
    await services.library.sync_movies()
    kept = world.movies
    world.movies = kept[:15]  # half of it gone at once
    t = await _run_task(services, "movies_sync")
    assert "15 titles vanished" in t["last_message"]
    assert (await client.get("/api/movies")).json()["total"] == 30
    settings = (await client.get("/api/settings")).json()
    assert len(settings["movies_held"]) == 15
    log = (await client.get("/api/log?failures=true")).json()
    assert log["open_failures"] == 1 and "vanished from Radarr" in log["items"][0]["title"]
    # it was a hiccup: everything is back, the warning goes away by itself
    world.movies = kept
    await _run_task(services, "movies_sync")
    assert (await client.get("/api/log")).json()["open_failures"] == 0
    # and when it was on purpose, the user confirms
    world.movies = []
    await _run_task(services, "movies_sync")
    r = await client.post("/api/library/confirm-removed", json={"kind": "movies"})
    assert r.json()["removed"] == 30
    assert (await client.get("/api/movies")).json()["total"] == 0
    assert (await client.get("/api/settings")).json()["movies_held"] == []


async def test_vanished_episodes_are_held_too(services, world):
    world.add_series(9, "S", "/tv/S", [(1, n, f"/tv/S/S.S01E{n:02d}.mkv") for n in range(1, 31)])
    await services.library.sync_shows()
    world.series = []
    summary = await services.library.sync_shows()
    assert summary.held == 30 and summary.held_titles == ["S"]
    summary = await services.library.sync_shows(confirm_removed=True)
    assert summary.removed == 1


async def test_radarr_down_is_a_readable_failure(services, client):
    def dead(req):
        return httpx.Response(503, text="apikey=rk-123456789 unavailable")

    services.library.http = httpx.AsyncClient(transport=httpx.MockTransport(dead))
    t = await _run_task(services, "movies_sync")
    assert t["last_status"] == "error"
    item = (await client.get("/api/log?failures=true")).json()["items"][0]
    assert item["title"] == "Radarr did not answer" and item["action"] == "connections"
    assert "rk-123456789" not in str(item)


# ============================================================================ leftovers
async def test_leftovers_ask_first_then_delete_only_ours(services, world, client):
    await _translated(services, world, "ABC")
    for name in "AB":  # Radarr deleted the movie and its video, not the subtitles
        (services.media / "movies" / name / f"{name}.mkv").unlink()
    (services.media / "movies" / "A" / "A.fr.srt").write_text("someone else's", encoding="utf-8")
    world.movies = [m for m in world.movies if m["title"] == "C"]
    await _run_task(services, "movies_sync")
    assert _he(services, "A").exists() and _he(services, "B").exists()  # asks first
    groups = (await client.get("/api/leftovers")).json()
    assert sorted(g["title"] for g in groups) == ["A (2020)", "B (2020)"]
    key = next(g["key"] for g in groups if g["title"] == "A (2020)")
    r = await client.post("/api/leftovers/delete", json={"keys": [key]})
    assert r.json() == {"deleted": 1, "kept": 0, "failed": 0}
    assert not _he(services, "A").exists() and _he(services, "B").exists() and _he(services, "C").exists()
    assert (services.media / "movies" / "A" / "A.fr.srt").exists() and (services.media / "movies" / "A" / "A.en.srt").exists()


async def test_leftover_rules(services, world, client):
    await _translated(services, world, "ABCD")
    (services.media / "movies" / "A" / "A.mkv").unlink()
    _he(services, "A").write_text("I corrected this by hand", encoding="utf-8")  # changed: no longer ours
    # B: only removed from Radarr, the video stays
    shutil.rmtree(services.media / "movies" / "C")  # the whole folder went
    world.movies = [m for m in world.movies if m["title"] == "D"]
    await services.library.sync_movies(confirm_removed=True)
    assert (await client.get("/api/leftovers")).json() == []
    await services.leftovers.remove()
    assert _he(services, "A").exists() and _he(services, "B").exists()


async def test_delete_right_away_mode(services, world):
    await _translated(services, world, "ABC")
    await services.store.update({"leftovers_mode": "delete"})
    (services.media / "movies" / "A" / "A.mkv").unlink()
    world.movies = [m for m in world.movies if m["title"] != "A"]
    await _run_task(services, "movies_sync")
    assert not _he(services, "A").exists() and _he(services, "B").exists()


async def test_offline_nas_deletes_nothing_and_forgets_nothing(services, world, client, sessionmaker_):
    await _translated(services, world, "AB")
    (services.media / "movies" / "A" / "A.mkv").unlink()
    world.movies = world.movies[1:]
    await services.library.sync_movies()
    services.media.rename(services.media.with_name("unplugged"))
    services.media.mkdir()  # an empty mount point
    r = await services.leftovers.remove()
    assert r["deleted"] == 0 and r["failed"] == 1
    async with sessionmaker_() as s:
        assert len((await s.execute(select(WrittenFile))).scalars().all()) == 2


async def test_replaced_video_leaves_its_old_subtitle_as_leftover(services, world, client):
    await _translated(services, world, "A")
    folder = services.media / "movies" / "A"
    (folder / "A.mkv").unlink()
    make_video(folder, "A.2160p", {"en": SRT_EN})
    world.movies[0]["movieFile"]["path"] = "/movies/A/A.2160p.mkv"
    await services.library.sync_movies()
    (group,) = (await client.get("/api/leftovers")).json()
    assert group["reason"] == "replaced" and group["files"] == [str(_he(services, "A"))]


# ============================================================================ log
async def test_failures_in_plain_words():
    p = service_problem("Claude", 1, 401, "invalid x-api-key", True)
    assert p.title == "Claude did not accept your key" and "still translating" in p.hint and p.action == "services"
    assert "no credit" in service_problem("X", 1, 402, "", False).title
    p = request_problem("Dune (2021)", 7, PermissionError(errno.EACCES, "denied"), 1240)
    assert "not saved" in p.title and "write" in p.hint and "1,240" in p.detail and p.action == "retry"


async def test_log_api(services, client):
    j = services.translator.journal
    await j.note("Dune is ready", "1,240 lines")
    await j.fail(Problem("Claude did not answer", "Try later", "services", "1", "key rk-123456789 refused", "service:1"))
    await j.fail(Problem("Claude did not answer", "Try later", "services", "1", "again", "service:1"))
    data = (await client.get("/api/log")).json()
    assert data["open_failures"] == 1 and len(data["items"]) == 2  # the same problem is one entry
    assert len((await client.get("/api/log?q=dune")).json()["items"]) == 1
    fail = (await client.get("/api/log?failures=true")).json()["items"][0]
    export = (await client.get("/api/log/export")).text
    assert "FAILED Claude did not answer" in export and "rk-123456789" not in export
    assert (await client.post(f"/api/log/{fail['id']}/resolve")).json()["open_failures"] == 0


async def test_log_keeps_thirty_days(services, sessionmaker_):
    async with sessionmaker_() as s:
        s.add(LogEntry(title="old", level="INFO", source="", time=datetime.now(timezone.utc) - timedelta(days=31)))
        s.add(LogEntry(title="new", level="INFO", source=""))
        await s.commit()
    assert await services.translator.journal.prune() == 1


# ============================================================================ databases of earlier versions
async def test_old_database_gets_the_new_columns(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE translation_requests (id INTEGER PRIMARY KEY, media_type VARCHAR(10) NOT NULL, movie_id INTEGER,
          episode_id INTEGER, title VARCHAR(600) NOT NULL, source_path VARCHAR(1000) NOT NULL, source_lang VARCHAR(15),
          target_lang VARCHAR(15) NOT NULL, output_path VARCHAR(1000) NOT NULL, status VARCHAR(20) NOT NULL,
          "trigger" VARCHAR(15) NOT NULL, options_json TEXT, progress INTEGER NOT NULL, total_lines INTEGER NOT NULL,
          done_lines INTEGER NOT NULL, flagged_lines INTEGER NOT NULL, detected_lang VARCHAR(15), secondary_langs_json TEXT,
          error TEXT, tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL, cost_usd FLOAT NOT NULL,
          created_at DATETIME NOT NULL, started_at DATETIME, completed_at DATETIME);
        INSERT INTO translation_requests VALUES (1,'movie',NULL,NULL,'Old film','a.srt','en','he','a.he.srt','completed',
          'manual',NULL,100,5,5,0,'en','[]',NULL,1,1,0.1,'2026-01-01 00:00:00',NULL,NULL);
    """)
    con.commit()
    con.close()
    engine = dbmod.make_engine(f"sqlite+aiosqlite:///{path.as_posix()}")
    dbmod.set_engine(engine)
    await dbmod.init_db()
    await dbmod.init_db()  # and again on the next start
    async with dbmod.session_factory()() as s:
        old = await s.get(TranslationRequest, 1)
        assert old.title == "Old film" and old.context_level == "scene" and old.queue_order == 0 and old.batch_id is None
        assert (await s.execute(text("SELECT count(*) FROM batches"))).scalar() == 0
    await engine.dispose()


async def test_library_syncs_once_right_after_an_update(services, world):
    assert sorted(await services.tasks.run_first()) == ["movies_sync", "shows_sync"]
    while any(services.tasks.is_running(n) for n in ("movies_sync", "shows_sync")):
        await asyncio.sleep(0.01)
    assert await services.tasks.run_first() == []  # from now on the schedule decides
    await services.store.update({"sync_level": 0})  # an update that reads something new, such as the wide pictures
    assert sorted(await services.tasks.run_first()) == ["movies_sync", "shows_sync"]
    while any(services.tasks.is_running(n) for n in ("movies_sync", "shows_sync")):
        await asyncio.sleep(0.01)
    assert await services.tasks.run_first() == []


@pytest.mark.parametrize("kind", ["movies", "shows"])
async def test_the_database_stays_free_while_the_disk_is_read(services, world, monkeypatch, kind):
    """A NAS can take minutes to scan; the other sync and the translations have to be able to save."""
    make_video(services.media / "movies" / "A", "A", {"en": SRT_EN})
    world.add_movie(1, "A", "/movies/A/A.mkv")
    make_video(services.media / "tv" / "S", "S01E01", {"en": SRT_EN})
    world.add_series(1, "S", "/tv/S", [(1, 1, "/tv/S/S01E01.mkv")])
    real, wrote = library.scan_video, []

    async def scan(*args):
        async with services.sessionmaker() as s:
            await s.execute(text("PRAGMA busy_timeout=50"))
            s.add(LogEntry(level="INFO", source="tasks", title="written during the scan"))
            await s.commit()
        wrote.append(1)
        return await real(*args)

    monkeypatch.setattr(library, "scan_video", scan)
    await getattr(services.library, f"sync_{kind}")()
    assert wrote
