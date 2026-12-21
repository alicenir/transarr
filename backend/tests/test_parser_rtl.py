from pathlib import Path

import pysubs2
import pytest
from bidi import get_display

from app.services import parser as P
from app.services import rtl_formatter as R

from .rtl_cases import CASES


# ------------------------------------------------------------------ parsing
def test_parse_srt_preserves_timing_tags_and_sdh(fixtures_dir: Path):
    sub = P.parse_subtitle_file(fixtures_dir / "mixed.en.srt")
    assert len(sub.cues) == 11
    c1 = sub.cues[0]
    assert (c1.start_ms, c1.end_ms) == (1000, 3500)
    assert c1.text == "<i>Previously on the show...</i>"
    assert sub.cues[1].is_pure_sdh and sub.cues[1].is_sdh
    assert sub.cues[2].is_sdh and not sub.cues[2].is_pure_sdh  # SPEAKER: prefix + dialogue
    assert sub.cues[2].text == "JOHN: We need to leave right now,\nbefore they find us."
    assert sub.cues[9].text.startswith("<b>This is the final warning</b>")
    assert [c.index for c in sub.cues] == list(range(1, 12))


def test_parse_ass_keeps_positioning_prefix_and_skips_comments(fixtures_dir: Path):
    sub = P.parse_subtitle_file(fixtures_dir / "styled.ass")
    assert len(sub.cues) == 2
    sign, dlg = sub.cues
    assert sign.prefix == r"{\an8\pos(960,100)}"
    assert sign.text == "Welcome to Springfield"
    assert sign.style == "Sign"
    assert dlg.text == "<i>I can't believe</i> it's really you.\nHow have you been?"


def test_parse_vtt(fixtures_dir: Path):
    sub = P.parse_subtitle_file(fixtures_dir / "simple.vtt")
    assert [c.text for c in sub.cues] == ["Hello there, my old friend.", "<i>Is anyone home?</i>"]
    assert sub.cues[1].start_ms == 3500


def test_markup_roundtrip():
    ass = r"{\i1}Hi{\i0} there\N{\b1}bold{\b0}"
    markup, prefix = P.ass_to_markup(ass)
    assert markup == "<i>Hi</i> there\n<b>bold</b>" and prefix == ""
    assert P.markup_to_ass(markup) == ass


def test_balance_tags():
    assert P.balance_tags("<i>open") == "<i>open</i>"
    assert P.balance_tags("stray</b> text") == "stray text"
    assert P.balance_tags("<i></i>x") == "x"


# ------------------------------------------------------------------ SDH
@pytest.mark.parametrize(
    "text,pure",
    [("[DOOR SLAMS]", True), ("(sighs)", True), ("MAN: (shouting) Hey!", False), ("<i>[music]</i>", True)],
)
def test_sdh_detection(text, pure):
    assert P.has_sdh(text)
    assert P.is_pure_sdh(text) is pure


def test_time_is_not_speaker():
    assert not P.has_sdh("Meet me at 10:30 tomorrow")


def test_strip_sdh():
    assert P.strip_sdh("JOHN: We go now.") == "We go now."
    assert P.strip_sdh("(sighs) Fine.") == "Fine."
    assert P.strip_sdh("- [gasps]\n- MARY: Run!") == "- Run!"


def test_sdh_modes(fixtures_dir: Path):
    cues = P.parse_subtitle_file(fixtures_dir / "mixed.en.srt").cues
    assert len(P.apply_sdh_mode(cues, "translate")) == 11
    skipped = P.apply_sdh_mode(cues, "skip")
    assert len(skipped) == 10 and all(not c.is_pure_sdh for c in skipped)
    stripped = P.apply_sdh_mode(cues, "strip_tags")
    assert len(stripped) == 10
    assert stripped[1].text.startswith("We need to leave")
    assert any(c.text.startswith("Fine.") for c in stripped)


def test_passthrough_detection():
    assert not P.needs_translation("♪")
    assert not P.needs_translation("...")
    assert P.needs_translation("♪ la la ♪")


# ------------------------------------------------------------------ paths & langs
@pytest.mark.parametrize("code", ["he", "heb", "iw", "he-IL", "HE_il"])
def test_hebrew_codes_normalize(code):
    assert P.normalize_lang(code) == "he"


def test_derive_output_path():
    assert P.derive_output_path("/m/Movie.2020.en.forced.srt", "he").name == "Movie.2020.he.srt"
    assert P.derive_output_path("/m/Movie.2020.mkv", "he").name == "Movie.2020.he.srt"
    assert P.derive_output_path("/m/Show.S01E01.eng.ass", "he", ext=".ass").name == "Show.S01E01.he.ass"
    assert P.derive_output_path("/m/Up.srt", "ar").name == "Up.ar.srt"
    assert P.derive_output_path("/m/Up.mkv", "es", tag="transarr").name == "Up.es.transarr.srt"
    # source sidecar named after the video: output is named after the video
    assert P.derive_output_path("/m/Up.en.sdh.srt", "he", video_path="/m/Up.mkv").name == "Up.he.srt"


@pytest.mark.parametrize(
    "name,lang,caption,tags",
    [
        ("Movie.en.srt", "en", "none", []),
        ("Movie.eng.sdh.srt", "en", "sdh", []),
        ("Movie.en.hi.srt", "en", "sdh", []),
        ("Movie.hi.srt", "hi", "none", []),
        ("Movie.pt-BR.forced.srt", "pt-br", "forced", []),
        ("Movie.he.transarr.srt", "he", "none", ["transarr"]),
        ("Movie.srt", None, "none", []),
        ("Movie.English.srt", "en", "none", []),
    ],
)
def test_parse_sidecar_name(name, lang, caption, tags):
    n = P.parse_sidecar_name(f"/m/{name}", "Movie")
    assert (n.lang, n.caption, n.tags) == (lang, caption, tags)


def test_cp1255_hebrew_is_decoded():
    raw = "1\n00:00:01,000 --> 00:00:02,000\nשלום עולם, מה שלומך?\n".encode("cp1255")
    assert "שלום עולם" in P.decode_subtitle_bytes(raw)


def test_cp1251_cyrillic_is_decoded():
    raw = "1\n00:00:01,000 --> 00:00:02,000\nПривет, как дела?\n".encode("cp1251")
    assert "Привет" in P.decode_subtitle_bytes(raw)


def test_valid_sub_checks_script(tmp_path):
    fake = tmp_path / "Movie.he.srt"
    fake.write_text("1\n00:00:01,000 --> 00:00:02,000\nThis is actually English text\n", encoding="utf-8")
    real = tmp_path / "Movie2.he.srt"
    real.write_text("1\n00:00:01,000 --> 00:00:02,000\nזה באמת עברית\n", encoding="utf-8")
    assert not P.is_valid_sub_for(fake, "he")
    assert P.is_valid_sub_for(real, "he")
    assert P.is_valid_sub_for(fake, "es")  # Latin targets: can't tell by script


# ------------------------------------------------------------------ wrapping
def test_short_line_stays_single():
    assert R.smart_wrap("שלום עולם") == "שלום עולם"


def test_wrap_two_lines_max_42_no_orphan():
    text = "אני לא מאמין שזה באמת אתה אחרי כל השנים האלה שעברו עלינו"
    out = R.smart_wrap(text, 42, 2)
    lines = out.split("\n")
    assert len(lines) == 2
    assert all(len(ln) <= 42 for ln in lines)
    assert not R.has_orphan_tail(out)


def test_wrap_avoids_single_word_tail():
    # naive greedy fill would leave "סוף" alone on line 2
    text = "א" * 20 + " " + "ב" * 20 + " סוף"
    out = R.smart_wrap(text, 42, 2)
    assert not R.has_orphan_tail(out)


def test_dialogue_lines_preserved():
    text = "- אתה בא איתי?\n- אני לא יכול, לא הלילה."
    assert R.smart_wrap(text) == text


def test_wrap_ignores_tags_in_length():
    text = "<i>" + "מילה " * 8 + "</i>"
    assert "\n" not in R.smart_wrap(text.strip(), 42, 2)


def test_wrap_strips_existing_bidi():
    assert R.smart_wrap("\u200fשלום") == "שלום"


def test_wrap_keeps_names_and_small_words_together():
    a = R.smart_wrap("הם גרים כבר הרבה מאוד שנים בעיר New York יחד עם הילדים")
    assert "New York" in a and len(a.split("\n")) == 2
    b = R.smart_wrap("אני רוצה שתביא לי בבקשה את המפתחות של הבית לפני שאתה הולך")
    assert not b.split("\n")[0].endswith((" את", " של"))


# ------------------------------------------------------------------ bidi
# bidi.get_display is an independent implementation of the Unicode direction rules: it answers "what would
# a player show". base "L" = a player that starts every line from the left, "R" = one that starts Hebrew
# from the right. rtl_cases marks the pieces that must read left to right as ⟦…⟧, which gives the truth.
def _shown(text: str, base: str) -> str:
    return R.strip_bidi(get_display(text, base_dir=base)).strip()


def _truth(case: str) -> str:
    return _shown(case.replace("⟦", R.LRI).replace("⟧", R.PDI), "R")


def _clean(case: str) -> str:
    return case.replace("⟦", "").replace("⟧", "")


@pytest.mark.parametrize("case", CASES)
def test_default_format_reads_right_on_every_kind_of_player(case):
    line = R.mark_line(_clean(case))
    assert _shown(line, "L") == _truth(case)
    assert _shown(line, "R") == _truth(case)


@pytest.mark.parametrize("case", CASES)
def test_standard_format_reads_right_on_players_that_know_hebrew(case):
    assert _shown(R.mark_line(_clean(case), "standard"), "R") == _truth(case)


@pytest.mark.parametrize("case", ["לא ייאמן, סוף סוף הגעת!", "- למה אני?", "הוא עובד ב-⟦NASA⟧ משנת ⟦1998⟧.",
                                  "טיסה ⟦747⟧ ל-⟦New York⟧ יוצאת ב-⟦7:45⟧."])
def test_flipped_format_needs_no_marks(case):
    line = R.mark_line(_clean(case), "flipped")
    assert R.strip_bidi(line) == line
    assert _shown(line, "L") == _truth(case)


def test_marks_go_around_tags_not_inside_them():
    out = R.add_rtl_marks("<i>שורה S01E02</i>\nשורה שנייה")
    first, second = out.split("\n")
    assert first.startswith(R.RLE + "<i>") and first.endswith("</i>" + R.PDF)
    assert R.LRE + "S01E02" + R.PDF in first
    assert second == f"{R.RLE}שורה שנייה{R.PDF}"


def test_leading_full_stop_is_moved_back():
    assert R.fix_punctuation(".הוא הלך") == "הוא הלך."
    assert R.fix_punctuation("<i>!די</i>") == "<i>די!</i>"
    assert R.fix_punctuation("...ואז הוא הלך.") == "...ואז הוא הלך."


def test_line_without_hebrew_stays_left_to_right():
    assert R.mark_line("Let it be, let it be.") == R.LRE + "Let it be, let it be." + R.PDF


def test_plain_format_has_no_controls():
    out = R.format_text("שלום Bob, מה קורה?", "he", mode="plain")
    assert out == R.strip_bidi(out)


def test_ltr_target_never_gets_bidi_marks():
    out = R.format_text("Hola Bob, ¿qué tal?", "es")
    assert out == R.strip_bidi(out)


def test_arabic_target_gets_rtl_marks():
    assert R.format_text("مرحبا Bob", "ar").startswith(R.RLE)


# ------------------------------------------------------------------ serialisation
def test_write_srt_with_bom_roundtrips():
    cues = [R.OutCue(1000, 2500, "<i>שלום</i>"), R.OutCue(3000, 4000, "שורה\nשנייה")]
    srt = R.write_srt(cues, bom=True)
    assert srt.startswith("\ufeff1\n00:00:01,000 --> 00:00:02,500\n<i>שלום</i>\n")
    back = P.parse_subtitle_text(srt, "srt")
    assert [c.text for c in back.cues] == ["<i>שלום</i>", "שורה\nשנייה"]
    assert back.cues[0].start_ms == 1000


def test_write_ass_rtl_keeps_styles_and_prefix(fixtures_dir: Path):
    src = P.parse_subtitle_file(fixtures_dir / "styled.ass")
    out_cues = [
        R.OutCue(c.start_ms, c.end_ms, R.format_text("ברוכים הבאים", "he"), c.prefix, c.style) for c in src.cues
    ]
    ass = R.write_ass(out_cues, "he", src.source)
    parsed = pysubs2.SSAFile.from_string(ass)
    assert parsed.styles["Sign"].encoding == 177
    assert parsed.events[0].text.startswith(r"{\an8\pos(960,100)}" + R.RLE)
    assert parsed.events[0].style == "Sign"


def test_write_ass_cyrillic_charset():
    ass = R.write_ass([R.OutCue(0, 1000, "Привет")], "ru")
    assert pysubs2.SSAFile.from_string(ass).styles["Default"].encoding == 204


def test_write_ass_rtl_from_srt_sets_hebrew_defaults():
    ass = R.write_ass([R.OutCue(0, 1000, R.mark_line("שלום"))], "he")
    parsed = pysubs2.SSAFile.from_string(ass)
    assert parsed.styles["Default"].encoding == 177
    assert parsed.styles["Default"].alignment == pysubs2.Alignment.BOTTOM_CENTER
