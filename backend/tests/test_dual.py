"""The two-language file: off by default, written next to the subtitle, never counted as the subtitle itself."""
from sqlalchemy import select

from app.models import TranslationLine, TranslationRequest, WrittenFile
from app.services import selection
from app.services.bulk import Scope
from app.services.parser import parse_sidecar_name, strip_tags
from app.services.translator import dual_path, render_dual

from .test_bulk import _library, _settle


def test_names_and_how_they_are_read():
    assert dual_path("/m/A/A.he.srt").endswith("A.he.dual.srt")
    assert dual_path("/m/A/A.he.hi.ass").endswith("A.he.hi.dual.srt")
    assert parse_sidecar_name("A.he.dual.srt", "A").caption == "dual"
    assert parse_sidecar_name("A.he.hi.dual.srt", "A").caption == "dual"
    assert strip_tags("<i>Hello</i> {\\an8}there") == "Hello there"


def test_a_dual_file_never_stands_in_for_the_subtitle():
    class S:
        def __init__(self, lang, caption, kind="sidecar", valid=True, created_by_us=False):
            self.lang, self.caption, self.kind, self.valid, self.created_by_us = lang, caption, kind, valid, created_by_us
            self.fmt, self.path = "srt", f"x.{lang}.{caption}.srt"

    assert selection.target_state([S("he", "dual")], "he") == "missing"
    assert selection.target_state([S("he", "dual"), S("he", "none")], "he") == "have"
    assert selection.pick_source([S("en", "dual"), S("en", "none")], ["en"], ["he"]).caption == "none"


async def test_written_when_on_and_only_then(services, world):
    await _library(services, world, movies="A", episodes=0)
    await services.bulk.start(Scope(all_missing=True), "scene")
    services.translator.start()
    await _settle(services)
    folder = services.media / "movies" / "A"
    assert (folder / "A.he.srt").exists() and not (folder / "A.he.dual.srt").exists()

    await services.store.update({"dual_enabled": True})
    async with services.sessionmaker() as s:
        req = (await s.execute(select(TranslationRequest))).scalars().one()
        await services.translator.rewrite_output(s, req)
    text = (folder / "A.he.dual.srt").read_text(encoding="utf-8-sig")
    first = text.split("\n\n")[0].split("\n")
    assert len(first) >= 4 and first[3].startswith('<font color="#c8c8c8"><i>This is English')
    async with services.sessionmaker() as s:
        assert await s.get(WrittenFile, str(folder / "A.he.dual.srt")) is not None

    await services.store.update({"dual_original_on_top": True})
    async with services.sessionmaker() as s:
        req = (await s.execute(select(TranslationRequest))).scalars().one()
        lines = list((await s.execute(select(TranslationLine).where(TranslationLine.request_id == req.id))).scalars())
        top = render_dual(req, lines, services.store).split("\n\n")[0].split("\n")
    assert top[2].startswith("<font")


async def test_someone_elses_dual_file_is_left_alone(services, world):
    await _library(services, world, movies="A", episodes=0)
    folder = services.media / "movies" / "A"
    (folder / "A.he.dual.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nmine\n", encoding="utf-8")
    await services.store.update({"dual_enabled": True})
    await services.bulk.start(Scope(all_missing=True), "scene")
    services.translator.start()
    await _settle(services)
    assert (folder / "A.he.srt").exists()
    assert "mine" in (folder / "A.he.dual.srt").read_text(encoding="utf-8")
