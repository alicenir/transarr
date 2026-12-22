"""Learn from edits: the same correction twice becomes a Names and terms suggestion."""
from sqlalchemy import select

from app.models import EditNote, GlossaryTerm, TranslationLine, TranslationRequest
from app.services.bulk import Scope
from app.services.learn import Note, replacements, source_candidates, suggestions

from .test_bulk import _library, _settle


def test_word_changes():
    assert replacements("\u202bג'ון הלך הביתה", "ג'ונתן הלך הביתה") == [("ג'ון", "ג'ונתן")]
    assert replacements("<i>שלום רב</i>", "שלום רב") == []
    assert replacements("a b c d e f", "z y x w v u") == []  # a rewrite, not a word


def test_candidates_put_names_first():
    assert source_candidates(["Where is John going?", "John, wait!"])[0] == "John"
    assert source_candidates(["one", "two"]) == []


def test_needs_the_same_change_twice_and_skips_known_terms():
    notes = [Note(1, "he", 7, None, "John runs", "ג'ון רץ", "ג'ונתן רץ"),
             Note(2, "he", 7, None, "John sits", "ג'ון יושב", "ג'ונתן יושב"),
             Note(3, "he", None, 4, "Hello", "שלום", "היי")]
    (s,) = suggestions(notes, set())
    assert (s.old, s.new, s.show_id, s.movie_id, s.candidates[0], len(s.note_ids)) == ("ג'ון", "ג'ונתן", 7, None, "John", 2)
    assert suggestions(notes, {"ג'ונתן"}) == []
    assert suggestions(notes, set(), min_count=3) == []


async def test_from_edits_to_a_term(services, world, client):
    await _library(services, world, movies="A", episodes=0)
    await services.bulk.start(Scope(all_missing=True), "scene")
    services.translator.start()
    await _settle(services)
    async with services.sessionmaker() as s:
        req = (await s.execute(select(TranslationRequest))).scalars().one()
        lines = list((await s.execute(select(TranslationLine).where(TranslationLine.request_id == req.id)
                                      .order_by(TranslationLine.position))).scalars())
    for ln in lines[:2]:
        r = await client.patch(f"/api/requests/{req.id}/lines/{ln.id}", json={"target": ln.target.replace("תרגום", "תרגומון")})
        assert r.status_code == 200
    # editing an edited line again teaches nothing new
    await client.patch(f"/api/requests/{req.id}/lines/{lines[0].id}", json={"target": "משהו אחר"})
    async with services.sessionmaker() as s:
        assert len((await s.execute(select(EditNote))).scalars().all()) == 2

    (sug,) = (await client.get("/api/glossary/suggestions")).json()
    assert sug["old"] == "תרגום" and sug["new"] == "תרגומון" and sug["count"] == 2 and sug["movie_id"] == 1
    assert sug["candidates"][0] == "English" and sug["scope_title"] == "A"

    term = (await client.post(f"/api/glossary/suggestions/{sug['key']}", json={"source_term": "translation"})).json()
    assert term["target_term"] == "תרגומון" and term["movie_id"] == 1
    assert (await client.get("/api/glossary/suggestions")).json() == []
    assert (await client.delete(f"/api/glossary/suggestions/{sug['key']}")).status_code == 404
    async with services.sessionmaker() as s:
        assert len((await s.execute(select(GlossaryTerm))).scalars().all()) == 1


async def test_off_learns_nothing(services, world, client):
    await services.store.update({"learn_enabled": False})
    await _library(services, world, movies="A", episodes=0)
    await services.bulk.start(Scope(all_missing=True), "scene")
    services.translator.start()
    await _settle(services)
    async with services.sessionmaker() as s:
        req = (await s.execute(select(TranslationRequest))).scalars().one()
        ln = (await s.execute(select(TranslationLine).where(TranslationLine.request_id == req.id))).scalars().first()
    await client.patch(f"/api/requests/{req.id}/lines/{ln.id}", json={"target": "שונה"})
    async with services.sessionmaker() as s:
        assert (await s.execute(select(EditNote))).scalars().all() == []
    assert (await client.get("/api/glossary/suggestions")).json() == []
