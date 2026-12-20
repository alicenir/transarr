"""Per-cue validation of model output. Pure functions: no I/O.

Hard failures (trigger a surgical retry of that cue id only):
  missing_id   : id requested but absent from the response
  empty        : source has letters, output has none
  no_hebrew    : source has words, output contains no Hebrew letters
  leak:<r>     : >45% of output letters are Latin/Cyrillic/CJK after removing glossary terms
  too_long     : output wildly longer than source (merged neighbour / hallucination)
  too_short    : output wildly shorter than a long source (truncation)
Soft warnings (recorded, never retried):
  high_cps     : reading speed above 25 chars/sec for the cue duration
  long_lines   : a line exceeds the configured max line length after wrapping
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .parser import alpha_count, balance_tags, strip_markup
from .rtl_formatter import strip_bidi

_HEB = re.compile(r"[\u05D0-\u05EA]")
_LATIN = re.compile(r"[A-Za-z\u00C0-\u024F]")
_CYR = re.compile(r"[\u0400-\u04FF]")
_CJK = re.compile(r"[\u3040-\u30FF\u3400-\u4DBF\u4E00-\u9FFF\uAC00-\uD7AF]")


@dataclass
class GlossaryEntry:
    source_term: str
    hebrew_term: str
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
    # preserve music notes if the model dropped them
    if src_plain.startswith("♪") and not out_plain.startswith("♪"):
        t = "♪ " + t
    if src_plain.endswith("♪") and not strip_markup(t).strip().endswith("♪"):
        t = t + " ♪"
    return t


def _remove_glossary_terms(text: str, glossary: list[GlossaryEntry]) -> str:
    for g in sorted(glossary, key=lambda x: len(x.source_term), reverse=True):
        for term in (g.source_term, g.hebrew_term):
            if not term:
                continue
            flags = 0 if g.case_sensitive else re.I
            text = re.sub(re.escape(term), " ", text, flags=flags)
    return text


def leak_ratio(text: str, glossary: list[GlossaryEntry] | None = None) -> float:
    plain = strip_markup(text)
    if glossary:
        plain = _remove_glossary_terms(plain, glossary)
    heb = len(_HEB.findall(plain))
    foreign = len(_LATIN.findall(plain)) + len(_CYR.findall(plain)) + len(_CJK.findall(plain))
    total = heb + foreign
    return foreign / total if total else 0.0


def validate_cue(
    src: SourceCue,
    out: str | None,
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

    if src_alpha > 0 and alpha_count(text) == 0:
        reasons.append("empty")
    else:
        remaining = _remove_glossary_terms(out_plain, glossary)
        if src_alpha >= 2 and not _HEB.search(out_plain) and alpha_count(remaining) > 0:
            reasons.append("no_hebrew")
        ratio = leak_ratio(text, glossary)
        if ratio > leak_threshold and "no_hebrew" not in reasons:
            reasons.append(f"leak:{ratio:.2f}")

        src_len = len(strip_markup(src.text).strip())
        out_len = len(out_plain)
        if src_len and out_len > max(2.5 * src_len, src_len + 25):
            reasons.append("too_long")
        elif src_len >= 20 and out_len < 0.25 * src_len:
            reasons.append("too_short")
        if src.duration_ms > 0 and out_len / (src.duration_ms / 1000) > 25:
            warnings.append("high_cps")
        if any(len(ln) > max_line_chars + 8 for ln in out_plain.split("\n")) and out_len > 2 * max_line_chars:
            warnings.append("long_lines")

    return CueCheck(src.id, not reasons, text, reasons, warnings)


def validate_batch(
    sources: list[SourceCue],
    translations: dict[int, str],
    glossary: list[GlossaryEntry] | None = None,
    leak_threshold: float = 0.45,
    max_line_chars: int = 42,
) -> BatchValidation:
    result = BatchValidation()
    wanted = {s.id for s in sources}
    result.unexpected_ids = sorted(set(translations) - wanted)
    for s in sources:
        chk = validate_cue(s, translations.get(s.id), glossary, leak_threshold, max_line_chars)
        if chk.ok and chk.text is not None:
            result.ok[s.id] = chk.text
        else:
            result.failed[s.id] = ",".join(chk.reasons)
        if chk.warnings:
            result.warnings[s.id] = ",".join(chk.warnings)
    return result
