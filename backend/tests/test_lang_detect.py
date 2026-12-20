from pathlib import Path

from app.services import lang_detect as L
from app.services.parser import ParsedCue, parse_subtitle_file


def _cues(texts):
    return [ParsedCue(i + 1, i * 1000, i * 1000 + 900, t) for i, t in enumerate(texts)]


def test_detect_text_basic():
    assert L.detect_text("Where are you going tonight, my friend?") == "en"
    assert L.detect_text("¿Dónde está la biblioteca, por favor?") == "es"
    assert L.detect_text("שלום, מה שלומך היום?") == "he"
    assert L.detect_text("♪ ...") is None


def test_primary_and_secondary_in_mixed_file(fixtures_dir: Path):
    cues = parse_subtitle_file(fixtures_dir / "mixed.en.srt").cues
    rep = L.analyze_cues(cues)
    assert rep.primary == "en"
    # cue 4 (Spanish) and 9 (French) are explicit secondary-language dialogue
    assert 4 in rep.secondary_cues
    assert 9 in rep.secondary_cues
    assert set(rep.secondary) >= {"es", "fr"}
    # English cues are not secondary; pure SDH / note-only cues have no language
    assert 8 not in rep.secondary_cues
    assert rep.per_cue[11] is None


def test_short_cues_never_flagged_secondary():
    texts = ["I don't know what you mean by that, honestly."] * 10 + ["Sí, claro."]
    rep = L.analyze_cues(_cues(texts))
    assert rep.primary == "en"
    assert 11 not in rep.secondary_cues  # < 12 letters


def test_hebrew_cue_not_secondary():
    texts = ["We should get out of here before it is too late."] * 8 + ["אני לא מבין מה אתה רוצה ממני עכשיו"]
    rep = L.analyze_cues(_cues(texts))
    assert rep.per_cue[9] == "he"
    assert 9 not in rep.secondary_cues


def test_spanish_primary_with_english_secondary():
    es = "No puedo creer que hayas vuelto después de tantos años."
    texts = [es] * 12 + ["I have no idea what you are talking about right now."]
    rep = L.analyze_cues(_cues(texts))
    assert rep.primary == "es"
    assert 13 in rep.secondary_cues
    assert rep.secondary == ["en"]


def test_pure_sdh_ignored_for_primary():
    cues = _cues(["[EXPLOSION]"] * 30 + ["Bonjour, comment allez-vous aujourd'hui mon ami?"] * 3)
    for c in cues[:30]:
        c.is_sdh = c.is_pure_sdh = True
    assert L.detect_primary(cues) == "fr"
