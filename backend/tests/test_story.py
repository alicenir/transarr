"""Context: reading the story, characters and gender, scene batches, the cache, fixing one line."""
import json
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.main import create_app
from app.models import GlossaryTerm, Movie, Story, TranslationLine, TranslationRequest
from app.services import story
from app.services.translator import cache_key, needs_look, trim_repeats

from .conftest import SRT_EN, he_line, make_video

NOTES = {
    "summary": "Dana looks for her brother Tom.",
    "characters": [
        {"name": "Dana", "aliases": ["Dee"], "target_name": "דנה", "gender": "f", "note": "the older sister"},
        {"name": "Tom", "target_name": "טום", "gender": "m"},
        {"name": "The Boss", "gender": "alien"},
    ],
    "terms": [{"source": "Red Harbor", "target": "הנמל האדום"}, {"source": "", "target": "x"}],
    "scenes": [{"from": 1, "to": 4, "who": "Dana to Tom"}, {"from": 5, "to": 99, "who": "Tom to The Boss"}, {"from": "x"}],
}


@pytest.fixture
async def client(services):
    app = create_app()
    app.state.services = services
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


def _line(pos: int, start: int, end: int) -> TranslationLine:
    return TranslationLine(position=pos, start_ms=start, end_ms=end, source=f"line {pos}")


async def _translate(services, world, level: str) -> TranslationRequest:
    if not world.movies:
        make_video(services.media / "movies" / "Alpha", "Alpha", {"en": SRT_EN})
        world.add_movie(1, "Alpha", "/movies/Alpha/Alpha.mkv")
        await services.library.sync_movies()
    async with services.sessionmaker() as s:
        movie = (await s.execute(select(Movie))).scalar_one()
    await services.automation.queue_movie(movie.id, "manual", respect_rules=False, targets=["he"], allow_overwrite=True,
                                          context_level=level)
    async with services.sessionmaker() as s:
        rid = (await s.execute(select(TranslationRequest.id).order_by(TranslationRequest.id.desc()))).scalars().first()
    return await services.translator.run(rid)


# ============================================================================ pure parts
def test_batches_follow_scenes():
    lines, t = [], 0
    for i in range(1, 41):
        t += 10_000 if i in (18, 31) else 1000  # two real pauses
        lines.append(_line(i, t, t + 900))
    parts = story.split_batches(lines, 20, by_scene=True)
    assert [p[0].position for p in parts] == [1, 18, 31]
    assert [ln.position for p in parts for ln in p] == list(range(1, 41))
    assert [len(p) for p in story.split_batches(lines, 20, by_scene=False)] == [20, 20]


def test_batches_without_pauses_stay_within_size():
    lines = [_line(i, i * 1000, i * 1000 + 900) for i in range(1, 100)]
    parts = story.split_batches(lines, 20, by_scene=True)
    assert all(1 <= len(p) <= 20 for p in parts) and sum(len(p) for p in parts) == 99


def test_what_the_user_edited_is_never_overwritten():
    old = [{"name": "Dana", "aliases": ["Dee"], "target_name": "", "gender": "unknown", "note": ""},
           {"name": "Alex", "aliases": [], "target_name": "אלכס", "gender": "f", "note": "", "edited": True}]
    new = story.clean_characters([{"name": "Dee", "gender": "f", "target_name": "די"}, {"name": "Alex", "gender": "m", "note": "a cop"},
                                  {"name": "Tom", "gender": "m"}, "nonsense", {"name": ""}])
    out = {c["name"]: c for c in story.merge_characters(old, new)}
    assert out["Dana"]["gender"] == "f" and out["Dana"]["target_name"] == "די"
    assert out["Alex"]["gender"] == "f" and out["Alex"]["note"] == ""
    assert set(out) == {"Dana", "Alex", "Tom"}


def test_same_line_said_to_someone_else_is_another_cache_entry():
    def key(before, story_hash=""):
        return cache_key("Are you ready?", "en", "he", "m", "none", story_hash, before, "Yes.")

    assert key("Dana, come here.") != key("Tom, come here.")
    assert key("a", "x") != key("a", "y")
    assert key("a") == key("a")


def test_which_lines_need_a_look():
    ln = _line(1, 0, 1000)
    ln.status, ln.reviewed = "ok", False
    assert not needs_look(ln)
    ln.warnings = "unsure:man or woman?"
    assert needs_look(ln)
    ln.reviewed = True
    assert not needs_look(ln)


def test_trimming_repeats_leaves_the_users_own_lines_alone():
    def pair(**kw):
        a, b = _line(1, 0, 1000), _line(2, 1000, 2000)
        a.source, a.target, a.status, a.reviewed = "Okay. All right,", "אוקיי. בסדר, חזרנו לעסק.", "ok", False
        a.warnings = "high_cps|unsure:man or woman?"
        b.source, b.target, b.status = "you're back in business.", "חזרנו לעסק.", "ok"
        for k, v in kw.items():
            setattr(a, k, v)
        return [a, b]

    lines = pair()
    assert trim_repeats(lines, "he") == 1 and lines[0].target == "אוקיי. בסדר,"
    assert lines[0].warnings == "unsure:man or woman?"  # it is short enough to read now
    assert trim_repeats(lines, "he") == 0
    assert trim_repeats(pair(status="edited"), "he") == trim_repeats(pair(reviewed=True), "he") == 0


# ============================================================================ through the whole pipeline
async def test_full_story_reads_once_and_every_batch_knows_it(services, world, sessionmaker_):
    world.notes = NOTES
    world.said = {1: {"by": "Dana", "to": "Tom"}, 2: {"by": "Tom", "to": "Dana", "unsure": "one or several people?", "alt": "אתם מוכנים?"}}
    req = await _translate(services, world, "full")
    assert req.status == "needs_review" and req.flagged_lines == 1  # the unsure line
    assert [c["task"] for c in world.llm_calls][0] == "read_story"
    assert world.scripts[0].splitlines()[0] == "1|This is English sentence number 1 for testing."
    prompt = world.systems[1]
    assert "Dana" in prompt and "דנה" in prompt and "she" in prompt and "looks for her brother" in prompt
    assert any("Dana to Tom" in n for n in world.llm_calls[1]["scene_notes"])
    async with sessionmaker_() as s:
        row = (await s.execute(select(Story))).scalar_one()
        people = {c["name"]: c["gender"] for c in json.loads(row.characters_json)}
        term = (await s.execute(select(GlossaryTerm))).scalar_one()
        lines = (await s.execute(select(TranslationLine).order_by(TranslationLine.position))).scalars().all()
    assert people == {"Dana": "f", "Tom": "m", "The Boss": "unknown"}
    assert json.loads(row.scenes_json)[-1]["to"] == 7  # never past the last line
    assert term.source_term == "Red Harbor" and term.movie_id
    assert (lines[0].speaker, lines[0].addressee) == ("Dana", "Tom")
    assert "one or several" in lines[1].warnings

    # a second translation uses the saved notes, it doesn't read again
    await services.translator.reset_for_retry(req.id)
    await services.translator.run(req.id)
    assert len(world.scripts) == 1


async def test_reading_fails_but_the_film_is_still_translated(services, world, sessionmaker_):
    world.notes = ["not", "an", "object"]
    req = await _translate(services, world, "full")
    assert req.status == "completed", req.error
    assert req.done_lines == 7


async def test_quick_level_asks_for_no_speakers(services, world):
    await _translate(services, world, "quick")
    assert '"by"' not in world.systems[0]
    assert "scene_notes" not in world.llm_calls[0]


async def test_correcting_a_character_redoes_only_their_lines(services, world, client, sessionmaker_):
    world.notes = NOTES
    world.said = {1: {"by": "Dana", "to": "Tom"}, 3: {"by": "Tom", "to": "Dana"}, 5: {"by": "Tom", "to": "The Boss"}}
    req = await _translate(services, world, "full")
    data = (await client.get(f"/api/story/movie/{req.movie_id}")).json()
    assert data["characters"][0]["name"] == "Dana" and data["read_at"]
    data["characters"][0].update(gender="m", edited=True)
    r = await client.put(f"/api/story/movie/{req.movie_id}", json={"characters": data["characters"], "register": "slang"})
    assert r.status_code == 200 and r.json()["characters"][0]["gender"] == "m" and r.json()["register"] == "slang"
    found = (await client.get(f"/api/story/movie/{req.movie_id}/lines", params={"name": "Dana"})).json()
    assert found["total"] == 2 and found["request_ids"] == [req.id]

    calls = len(world.llm_calls)
    assert (await client.post(f"/api/requests/{req.id}/retranslate-people", json={"names": ["Dana"]})).status_code == 200
    await services.translator.run(req.id)
    sent = [c["id"] for call in world.llm_calls[calls:] for c in call.get("cues", [])]
    assert sorted(sent) == [1, 3]
    assert "Street slang" in world.systems[-1]


async def test_reading_from_the_title_page(services, world, client):
    world.notes = NOTES
    make_video(services.media / "movies" / "A", "A", {"en": SRT_EN})
    make_video(services.media / "movies" / "B", "B")
    world.add_movie(1, "A", "/movies/A/A.mkv")
    world.add_movie(2, "B", "/movies/B/B.mkv")
    await services.library.sync_movies()
    ids = {m["title"]: m["id"] for m in (await client.get("/api/movies")).json()["items"]}
    assert (await client.post(f"/api/story/movie/{ids['A']}/read", json={})).status_code == 200
    assert (await client.get(f"/api/story/movie/{ids['A']}")).json()["summary"] == NOTES["summary"]
    r = await client.post(f"/api/story/movie/{ids['B']}/read", json={})
    assert r.status_code == 409 and "no subtitle to read" in r.json()["detail"]
    assert (await client.get("/api/story/movie/999")).status_code == 404


async def test_fix_suggestion_changes_nothing_until_accepted(services, world, client):
    req = await _translate(services, world, "scene")
    line = (await client.get(f"/api/requests/{req.id}")).json()["lines"][2]
    r = await client.post(f"/api/requests/{req.id}/lines/{line['id']}/fix", json={"kind": "shorter"})
    assert r.json() == {"text": "שורה קצרה"}
    call = world.llm_calls[-1]
    assert call["task"] == "fix_line" and "58 letters" in call["instruction"] and len(call["around"]) == 6
    assert (await client.get(f"/api/requests/{req.id}")).json()["lines"][2]["target"] == line["target"]
    world.fix = "This is still English, sorry"
    r = await client.post(f"/api/requests/{req.id}/lines/{line['id']}/fix", json={"kind": "again"})
    assert r.status_code == 409


async def test_looks_good_clears_the_check(services, world, client):
    world.said = {2: {"by": "man", "to": "?", "unsure": "man or woman?", "alt": "את מוכנה?"}}
    req = await _translate(services, world, "scene")
    assert req.status == "needs_review"
    line = (await client.get(f"/api/requests/{req.id}")).json()["lines"][1]
    assert line["check"]
    r = (await client.patch(f"/api/requests/{req.id}/lines/{line['id']}", json={})).json()
    assert r["line"]["check"] is False and r["line"]["target"] == line["target"]
    assert r["request"]["status"] == "completed" and r["saved"] is True


async def test_a_doubt_that_changes_nothing_is_not_marked(services, world):
    world.said = {1: {"unsure": "who says it?"}, 2: {"unsure": "man or woman?", "alt": he_line(2) + "!"}}
    req = await _translate(services, world, "scene")
    assert req.status == "completed" and req.flagged_lines == 0


async def test_mark_the_rest_as_checked(services, world, client, sessionmaker_):
    world.said = {i: {"unsure": "man or woman?", "alt": "את מוכנה?"} for i in (1, 2, 3, 4)}
    req = await _translate(services, world, "scene")
    assert req.flagged_lines == 4
    before = Path(req.output_path).read_bytes()
    async with sessionmaker_() as s:
        lines = (await s.execute(select(TranslationLine).order_by(TranslationLine.position))).scalars().all()
        lines[1].status, lines[1].flag_reason = "flagged", "too_long"
        lines[2].status, lines[2].flag_reason, lines[2].target = "flagged", "service_error", None
        await s.commit()
    r = (await client.post(f"/api/requests/{req.id}/check-rest")).json()
    assert (r["checked"], r["left"]) == (3, 1)  # the line without a translation stays marked
    got = (await client.get(f"/api/requests/{req.id}")).json()
    assert [ln["position"] for ln in got["lines"] if ln["check"]] == [3] and got["status"] == "needs_review"
    assert Path(req.output_path).read_bytes() == before


async def test_mark_every_title_as_checked(services, world, client):
    world.said = {i: {"unsure": "man or woman?", "alt": "את מוכנה?"} for i in (1, 2)}
    req = await _translate(services, world, "scene")
    assert (await client.get("/api/queue")).json()["check"]["lines"] == 2
    assert (await client.post("/api/requests/check-all")).json() == {"ok": True, "checked": 2, "left": 0}
    assert (await client.get("/api/queue")).json()["check"] == {"titles": 0, "lines": 0, "first_id": None}
    assert (await client.get(f"/api/requests/{req.id}")).json()["status"] == "completed"


async def test_editing_a_line_leaves_a_foreign_file_alone(services, world, client, monkeypatch):
    monkeypatch.setattr("app.api.routes_requests.ensure_path_allowed", Path)  # the test library is not in /media

    req = await _translate(services, world, "scene")
    Path(req.output_path).write_text("a human translation", encoding="utf-8")
    line = (await client.get(f"/api/requests/{req.id}")).json()["lines"][0]
    r = (await client.patch(f"/api/requests/{req.id}/lines/{line['id']}", json={"target": "שלום"})).json()
    assert r["saved"] is False and Path(req.output_path).read_text(encoding="utf-8") == "a human translation"
    assert (await client.delete(f"/api/requests/{req.id}?delete_file=true")).status_code == 409
    assert (await client.post(f"/api/requests/{req.id}/save")).status_code == 200
    assert "שלום" in Path(req.output_path).read_text(encoding="utf-8")
