from app.services import validator as V

G = [V.GlossaryEntry("Springfield", "ספרינגפילד"), V.GlossaryEntry("NASA", "NASA", case_sensitive=True)]


def S(i, text, dur=2000):
    return V.SourceCue(i, text, dur)


def test_valid_hebrew_passes():
    chk = V.validate_cue(S(1, "Where are you going?"), "לאן אתה הולך?")
    assert chk.ok, chk.reasons


def test_missing_id_and_parity():
    res = V.validate_batch([S(1, "Hello there"), S(2, "Goodbye now")], {1: "שלום לך", 3: "extra"})
    assert res.ok == {1: "שלום לך"}
    assert res.failed == {2: "missing_id"}
    assert res.unexpected_ids == [3]


def test_empty_output_fails():
    chk = V.validate_cue(S(1, "I love you"), "   ")
    assert not chk.ok and chk.reasons == ["empty"]


def test_untranslated_echo_fails():
    chk = V.validate_cue(S(1, "We need to leave right now"), "We need to leave right now")
    assert not chk.ok and "wrong_script" in chk.reasons and "untranslated" in chk.reasons


def test_latin_leak_over_threshold_fails():
    chk = V.validate_cue(S(1, "The quick brown fox jumps over the lazy dog"), "השועל the quick brown fox jumps")
    assert not chk.ok
    assert any(r.startswith("leak:") for r in chk.reasons)


def test_leak_under_threshold_ok():
    chk = V.validate_cue(S(1, "I work at Google now"), "אני עובד עכשיו בחברת Google")
    assert chk.ok, chk.reasons


def test_glossary_terms_excluded_from_leak():
    # "NASA" kept in Latin by glossary decision: must not count as leak
    chk = V.validate_cue(S(1, "NASA called again"), "NASA התקשרה שוב", glossary=G)
    assert chk.ok, chk.reasons
    assert V.leak_ratio("NASA NASA NASA שוב", G) == 0.0


def test_cyrillic_and_cjk_leak():
    assert V.leak_ratio("привет мир") == 1.0
    assert V.leak_ratio("你好") == 1.0
    assert not V.validate_cue(S(1, "Hello world friend"), "привет мир друг").ok


def test_length_sanity():
    long_out = "מילה " * 60
    assert "too_long" in V.validate_cue(S(1, "Yes."), long_out).reasons
    assert "too_short" in V.validate_cue(S(1, "I told you a thousand times, the money is gone."), "כן").reasons


def test_high_cps_is_warning_only():
    chk = V.validate_cue(S(1, "Run, run, run, as fast as you can, now!", dur=500), "רוץ, רוץ, רוץ, הכי מהר שאתה יכול, עכשיו!")
    assert chk.ok
    assert "high_cps" in chk.warnings


def test_normalization_restores_music_notes_and_newlines():
    chk = V.validate_cue(S(1, "♪ Somewhere over the rainbow ♪"), "איפשהו מעבר לקשת")
    assert chk.ok
    assert chk.text.startswith("♪ ") and chk.text.endswith(" ♪")
    assert V.normalize_model_text("a", "שורה\\nשנייה") == "שורה\nשנייה"


def test_no_letters_source_passes_any_output():
    assert V.validate_cue(S(1, "..."), "...").ok


# ------------------------------------------------------------------ non-Hebrew targets
def test_spanish_target_echo_is_untranslated():
    chk = V.validate_cue(S(1, "We need to leave right now"), "We need to leave right now", "es")
    assert not chk.ok and chk.reasons == ["untranslated"]


def test_spanish_target_translation_passes():
    chk = V.validate_cue(S(1, "We need to leave right now"), "Tenemos que irnos ahora mismo", "es")
    assert chk.ok


def test_arabic_target_hebrew_output_is_wrong_script():
    chk = V.validate_cue(S(1, "We need to leave right now"), "אנחנו חייבים ללכת עכשיו", "ar")
    assert not chk.ok and "wrong_script" in chk.reasons


def test_russian_target_latin_leak():
    chk = V.validate_cue(S(1, "Call the doctor right now please"), "Позвони the doctor right now please", "ru")
    assert not chk.ok and any(r.startswith("leak") for r in chk.reasons)
