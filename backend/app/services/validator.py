"""Per-cue validation of model output for any target language. Pure functions: no I/O.

Hard failures (trigger a surgical retry of that cue id only):
  missing_id    : id requested but absent from the response
  empty         : source has letters, output has none
  wrong_script  : non-Latin target (Hebrew, Arabic, Cyrillic...) but no letters of that script
  leak:<r>      : >45% of output letters are in another script (glossary terms excluded)
  untranslated  : output identical to a multi-word source (the model echoed it back)
  too_long      : output wildly longer than source (merged neighbour / hallucination)
  too_short     : output wildly shorter than a long source (truncation)
  both_forms    : two forms with a slash ("you (m)/you (f)") instead of a choice
  repeats       : the same text as the cue next to it, though the sources differ (batch only)
Soft warnings (recorded, never retried):
  high_cps      : reading speed above 25 chars/sec for the cue duration
  long_lines    : a line exceeds the configured max line length after wrapping
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .. import languages
from .parser import alpha_count, balance_tags, strip_markup
from .rtl_formatter import strip_bidi


MAX_CPS = 20  # letters a second people can comfortably read; lines are written to fit this
CHECK_CPS = 25  # above this a person should look at the line


@dataclass
class GlossaryEntry:
    source_term: str
    target_term: str
    case_sensitive: bool = False


@dataclass
class SourceCue:
    id: int
    text: str
    duration_ms: int = 0


@dataclass
class CueCheck:
    id: int
    ok: bool
    text: str | None
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class BatchValidation:
    ok: dict[int, str] = field(default_factory=dict)
    failed: dict[int, str] = field(default_factory=dict)  # id -> reason(s)
    warnings: dict[int, str] = field(default_factory=dict)
    unexpected_ids: list[int] = field(default_factory=list)


def normalize_model_text(source: str, out: str) -> str:
    """Clean common model artefacts without changing meaning."""
    t = out.replace("\\n", "\n").replace("\r\n", "\n").replace("\r", "\n")
    t = strip_bidi(t).strip()
    t = re.sub(r"[ \t]+", " ", t)
    t = balance_tags(t)
    src_plain = strip_markup(source).strip()
    out_plain = strip_markup(t).strip()
    if src_plain.startswith("♪") and not out_plain.startswith("♪"):
        t = "♪ " + t
    if src_plain.endswith("♪") and not strip_markup(t).strip().endswith("♪"):
        t = t + " ♪"
    return t


def _remove_glossary_terms(text: str, glossary: list[GlossaryEntry]) -> str:
    for g in sorted(glossary, key=lambda x: len(x.source_term), reverse=True):
        for term in (g.source_term, g.target_term):
            if not term:
                continue
            flags = 0 if g.case_sensitive else re.I
            text = re.sub(re.escape(term), " ", text, flags=flags)
    return text


def leak_ratio(text: str, target_lang: str = "he", glossary: list[GlossaryEntry] | None = None) -> float:
    """Share of letters NOT in the target's script (0 for Latin targets: can't tell by script)."""
    target_script = languages.script(target_lang)
    if target_script == "latin":
        return 0.0
    plain = strip_markup(text)
    if glossary:
        plain = _remove_glossary_terms(plain, glossary)
    found = languages.letters(plain)
    if not found:
        return 0.0
    return 1.0 - languages.script_ratio(plain, target_script)


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", strip_markup(text).lower())


_BOTH_FORMS = re.compile(r"[^\W\d_]/[^\W\d_]")
_FINISHED = re.compile(r"[.?!][\"'”’)\]♪\s]*$")
_WORD = re.compile(r"[^\W_]+")


def same_words(a: str, b: str) -> bool:
    """Equal apart from tags, punctuation and spacing."""
    return _WORD.findall(strip_markup(a).lower()) == _WORD.findall(strip_markup(b).lower())


def _runs_on(source: str, next_source: str) -> bool:
    """The sentence continues in the next cue, and the next cue isn't simply said twice."""
    a, b = _words(source), _words(next_source)
    return bool(a and b) and a[-1] != b[-1] and not _FINISHED.search(strip_markup(source).replace("...", "…"))


def repeats_next(source: str, next_source: str, text: str, next_text: str) -> bool:
    """Both cues got the whole sentence. Short answers ("OK," / "All right,") may well be the same."""
    return _runs_on(source, next_source) and len(_words(text)) >= 3 and same_words(text, next_text)


def without_next(source: str, next_source: str, text: str, next_text: str) -> str:
    """``text`` without the words of the next cue at its end, when a split sentence was put in whole."""
    tail = _WORD.findall(strip_markup(next_text).lower())
    # tags are blanked, not removed, so that positions stay those of the text
    words = list(_WORD.finditer(re.sub(r"</?[a-zA-Z]>", lambda m: " " * len(m.group()), text)))
    if not tail or len(words) <= len(tail) or not _runs_on(source, next_source):
        return text
    if [m.group().lower() for m in words[-len(tail):]] != tail:
        return text
    cut = re.sub(r"\n\s*-\s*$", "", text[: words[-len(tail)].start()])
    cut = balance_tags(cut.rstrip()).rstrip()
    src_len = len(strip_markup(source).strip())
    if src_len >= 20 and len(strip_markup(cut)) < 0.25 * src_len:
        return text  # what is left can't be the whole cue
    return cut


def validate_cue(
    src: SourceCue,
    out: str | None,
    target_lang: str = "he",
    glossary: list[GlossaryEntry] | None = None,
    leak_threshold: float = 0.45,
    max_line_chars: int = 42,
) -> CueCheck:
    glossary = glossary or []
    if out is None:
        return CueCheck(src.id, False, None, ["missing_id"])
    text = normalize_model_text(src.text, out)
    reasons: list[str] = []
    warnings: list[str] = []
    src_alpha = alpha_count(src.text)
    out_plain = strip_markup(text).strip()
    target_script = languages.script(target_lang)

    if src_alpha > 0 and alpha_count(text) == 0:
        reasons.append("empty")
    else:
        remaining = _remove_glossary_terms(out_plain, glossary)
        if (
            target_script != "latin"
            and src_alpha >= 2
            and not languages.has_script(out_plain, target_script)
            and alpha_count(remaining) > 0
        ):
            reasons.append("wrong_script")
        ratio = leak_ratio(text, target_lang, glossary)
        if ratio > leak_threshold and "wrong_script" not in reasons:
            reasons.append(f"leak:{ratio:.2f}")
        src_words = _words(src.text)
        if len(src_words) >= 3 and _words(text) == src_words and not glossary_covers(src.text, glossary):
            reasons.append("untranslated")

        if _BOTH_FORMS.search(out_plain) and "/" not in strip_markup(src.text):
            reasons.append("both_forms")

        src_len = len(strip_markup(src.text).strip())
        out_len = len(out_plain)
        if src_len and out_len > max(2.5 * src_len, src_len + 25):
            reasons.append("too_long")
        elif src_len >= 20 and out_len < 0.25 * src_len:
            reasons.append("too_short")
        if src.duration_ms > 0 and out_len / (src.duration_ms / 1000) > CHECK_CPS:
            warnings.append("high_cps")
        if any(len(ln) > max_line_chars + 8 for ln in out_plain.split("\n")) and out_len > 2 * max_line_chars:
            warnings.append("long_lines")

    return CueCheck(src.id, not reasons, text, reasons, warnings)


def glossary_covers(text: str, glossary: list[GlossaryEntry]) -> bool:
    """True when the whole cue is glossary terms (e.g. a name that must stay as-is)."""
    if not glossary:
        return False
    return alpha_count(_remove_glossary_terms(strip_markup(text), glossary)) == 0


def validate_batch(
    sources: list[SourceCue],
    translations: dict[int, str],
    target_lang: str = "he",
    glossary: list[GlossaryEntry] | None = None,
    leak_threshold: float = 0.45,
    max_line_chars: int = 42,
) -> BatchValidation:
    result = BatchValidation()
    wanted = {s.id for s in sources}
    result.unexpected_ids = sorted(set(translations) - wanted)
    for s in sources:
        chk = validate_cue(s, translations.get(s.id), target_lang, glossary, leak_threshold, max_line_chars)
        if chk.ok and chk.text is not None:
            result.ok[s.id] = chk.text
        else:
            result.failed[s.id] = ",".join(chk.reasons)
        if chk.warnings:
            result.warnings[s.id] = "|".join(chk.warnings)
    twice: set[int] = set()
    for a, b in zip(sources, sources[1:]):
        if b.id == a.id + 1 and a.id in result.ok and b.id in result.ok:
            if repeats_next(a.text, b.text, result.ok[a.id], result.ok[b.id]):
                twice |= {a.id, b.id}
    for i in twice:
        del result.ok[i]
        result.failed[i] = "repeats"
    return result
