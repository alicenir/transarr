"""The "Translated by TransArr" line at the start of a subtitle."""
from sqlalchemy import select

from app.models import TranslationRequest
from app.services.credit import credit_text, free_slot, model_name

from .conftest import SRT_EN, make_video


def test_model_names_read_like_names():
    assert model_name("claude-haiku-5-5") == "Claude Haiku 5.5"
    assert model_name("gpt-6.2-sol") == "GPT 6.2 Sol"
    assert model_name("mistral-large-4-0") == "Mistral Large 4.0"
    assert model_name("google/gemma-4:27b") == "Gemma 4"
    assert model_name("claude-haiku-4-5-20251001") == "Claude Haiku 4.5"
    assert model_name("none") == model_name(None) == ""


def test_text_is_in_the_subtitles_language():
    assert credit_text("he", "claude-haiku-5-5") == "תורגם על ידי TransArr\nבאמצעות Claude Haiku 5.5"
    assert credit_text("pt-BR", "grok-4.7") == "Traduzido por TransArr\ncom Grok 4.7"
    assert credit_text("ja", None) == "Translated by TransArr"


def test_the_credit_never_covers_a_line():
    assert free_slot([(41041, 44127)]) == (1000, 6000)
    assert free_slot([(4500, 6000)]) == (1000, 4300)  # shorter, but long enough to read
    assert free_slot([(500, 2000), (2100, 4000), (12000, 13000)]) == (4200, 9200)
    assert free_slot([(0, 9000), (1000, 2000), (9500, 11000)]) == (11200, 16200)  # no pause: after the last line
    assert free_slot([]) == (1000, 6000)


async def test_only_added_when_turned_on(services, world, client, sessionmaker_):
    video = make_video(services.media / "movies" / "Alpha", "Alpha", {"en": SRT_EN})
    world.add_movie(1, "Alpha", "/movies/Alpha/Alpha.mkv")
    await services.library.sync_movies()
    movie = (await client.get("/api/library/wall")).json()["items"][0]
    await services.automation.queue_movie(movie["id"], "manual", respect_rules=False)
    async with sessionmaker_() as s:
        rid = (await s.execute(select(TranslationRequest.id))).scalar_one()
    done = await services.translator.run(rid)
    out = video.with_name("Alpha.he.srt")
    before = out.read_text(encoding="utf-8")
    assert "TransArr" not in before
    assert (await client.patch("/api/settings", json={"add_credit": True})).status_code == 200
    assert await services.translator.rewrite_all() == (1, 0)
    after = out.read_text(encoding="utf-8")
    assert after.count("TransArr") == 1 and after.count("-->") == before.count("-->") + 1
    starts = [b.split("\n")[1].split(" --> ")[0] for b in after.strip().split("\n\n")]
    assert starts == sorted(starts)
    assert (await client.get(f"/api/requests/{done.id}")).json()["total_lines"] == done.total_lines  # not a line to check
