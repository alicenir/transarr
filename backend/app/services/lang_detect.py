"""Offline per-file and per-cue language detection with lingua.

The detector is built lazily from a curated language set (TRANSARR_DETECT_LANGS) because loading
all 75 lingua models costs ~1 GB RAM; the curated set keeps it small while still covering the
languages that commonly appear as secondary dialogue inside English/other-language shows.
"""
from __future__ import annotations

import re
import threading
from collections import Counter
from dataclasses import dataclass

from .. import languages
from ..config import get_settings
from .parser import ParsedCue, alpha_count, strip_markup, strip_sdh

SECONDARY_MIN_ALPHA = 12

_HEBREW = re.compile(r"[\u0590-\u05FF]")
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)

_detector = None
_lock = threading.Lock()

# lingua uses NB for Norwegian Bokmål
_CODE_FIX = {"no": "nb"}


def _get_detector():
    global _detector
    with _lock:
        if _detector is None:
            from lingua import IsoCode639_1, LanguageDetectorBuilder

            codes = []
            for c in get_settings().detect_langs.split(","):
                c = _CODE_FIX.get(c.strip().lower(), c.strip().lower())
                if not c:
                    continue
                member = getattr(IsoCode639_1, c.upper(), None)
                if member is not None:
                    codes.append(member)
            if len(codes) < 2:
                codes = [IsoCode639_1.EN, IsoCode639_1.HE]
            _detector = LanguageDetectorBuilder.from_iso_codes_639_1(*codes).build()
        return _detector


def _to_code(language) -> str | None:  # noqa: ANN001
    if language is None:
        return None
    code = language.iso_code_639_1.name.lower()
    return "no" if code == "nb" else code


def hebrew_ratio(text: str) -> float:
    letters = _LETTER.findall(strip_markup(text))
    if not letters:
        return 0.0
    return sum(1 for ch in letters if _HEBREW.match(ch)) / len(letters)


def detect_text(text: str) -> str | None:
    plain = strip_markup(text).replace("\n", " ").strip()
    if not plain or alpha_count(plain) == 0:
        return None
    if hebrew_ratio(plain) >= 0.6:
        return "he"
    return _to_code(_get_detector().detect_language_of(plain))


def detect_with_confidence(text: str) -> tuple[str | None, float, dict[str, float]]:
    plain = strip_markup(text).replace("\n", " ").strip()
    if not plain or alpha_count(plain) == 0:
        return None, 0.0, {}
    if hebrew_ratio(plain) >= 0.6:
        return "he", 1.0, {"he": 1.0}
    values = _get_detector().compute_language_confidence_values(plain)
    conf = {_to_code(v.language): float(v.value) for v in values}
    if not values:
        return None, 0.0, {}
    top = values[0]
    return _to_code(top.language), float(top.value), conf


@dataclass
class FileLanguageReport:
    primary: str | None
    secondary: list[str]
    per_cue: dict[int, str | None]  # cue.index -> lang
    secondary_cues: set[int]


def _sample(cues: list[ParsedCue], limit: int) -> list[ParsedCue]:
    if len(cues) <= limit:
        return cues
    step = len(cues) / limit
    return [cues[int(i * step)] for i in range(limit)]


def detect_primary(cues: list[ParsedCue], sample_size: int = 300) -> str | None:
    """Majority vote (weighted by letter count) over sampled non-SDH cues."""
    candidates = [c for c in cues if not c.is_pure_sdh]
    texts = []
    for c in _sample(candidates, sample_size):
        t = strip_sdh(c.text) if c.is_sdh else c.text
        if alpha_count(t) >= 3:
            texts.append(strip_markup(t).replace("\n", " "))
    if not texts:
        return None
    votes: Counter[str] = Counter()
    detector = _get_detector()
    langs = detector.detect_languages_in_parallel_of(texts)
    for text, lang in zip(texts, langs):
        if hebrew_ratio(text) >= 0.6:
            code = "he"
        else:
            code = _to_code(lang)
        if code:
            votes[code] += alpha_count(text)
    return votes.most_common(1)[0][0] if votes else None


def analyze_cues(
    cues: list[ParsedCue],
    min_alpha: int | None = None,
    min_confidence: float = 0.5,
    target_lang: str | None = "he",
) -> FileLanguageReport:
    """Detect primary language and flag secondary-language cues.

    A cue is secondary when it has >= ``min_alpha`` letters, its detected language differs from
    the primary, it is not already in the target language, and lingua is reasonably confident
    (guards against short English lines being mis-detected as Dutch/Danish etc.).
    """
    min_alpha = SECONDARY_MIN_ALPHA if min_alpha is None else min_alpha

    def is_target(code: str | None) -> bool:
        return bool(target_lang) and languages.same_language(code, target_lang)

    primary = detect_primary(cues)
    per_cue: dict[int, str | None] = {}
    secondary_cues: set[int] = set()
    secondary_counts: Counter[str] = Counter()
    for c in cues:
        text = strip_sdh(c.text) if c.is_sdh else c.text
        n_alpha = alpha_count(text)
        if n_alpha == 0:
            per_cue[c.index] = None
            continue
        if n_alpha < min_alpha:
            # too short to be reliable on its own; inherit file language unless clearly Hebrew
            per_cue[c.index] = "he" if hebrew_ratio(text) >= 0.6 else primary
            continue
        lang, conf, values = detect_with_confidence(text)
        per_cue[c.index] = lang
        if (
            lang
            and primary
            and lang != primary
            and not is_target(lang)
            and conf >= min_confidence
            and values.get(primary, 0.0) < conf
        ):
            secondary_cues.add(c.index)
            secondary_counts[lang] += 1
        elif lang and lang != primary and not is_target(lang) and conf < min_confidence:
            # low confidence: treat as primary to avoid false secondary flags
            per_cue[c.index] = primary
    return FileLanguageReport(
        primary=primary,
        secondary=[lang for lang, _ in secondary_counts.most_common()],
        per_cue=per_cue,
        secondary_cues=secondary_cues,
    )
