"""Line wrapping, RTL/BiDi formatting and subtitle serialisation.

Every target gets: logical-order UTF-8, bidi controls stripped, balanced 2-line wrap without
single-word orphans, optional BOM.

RTL targets (Hebrew, Arabic, Persian, Urdu, Yiddish) additionally get, when ``rtl_marks`` is on:
RLM (U+200F) at the start of every line and LRI…PDI (U+2066…U+2069) isolates around embedded
Latin words, numbers and codes, so punctuation and numbers render on the correct side even in
players without full bidi support.

ASS output keeps the source styles and positioning override tags and sets the charset of the
target script (177 Hebrew, 178 Arabic, 204 Cyrillic, 161 Greek...).
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

import pysubs2

from .. import languages
from .parser import markup_to_ass, strip_markup

RLM = "\u200f"
LRI = "\u2066"
PDI = "\u2069"
_BIDI_CONTROLS = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069\u061c]")
_TAG_SPLIT = re.compile(r"(</?(?:i|b|u)>)", re.I)

_LTR_CH = r"A-Za-z0-9\u00C0-\u024F"
_LTR_TOKEN = rf"[$€£]?[{_LTR_CH}](?:[{_LTR_CH}.,:/\-+%#&'_@]*[{_LTR_CH}%])?"
_LTR_RUN = re.compile(rf"{_LTR_TOKEN}(?:[ \t]+{_LTR_TOKEN})*")
_PUNCT_END = (",", ".", "?", "!", ":", ";", "…", "-")


def strip_bidi(text: str) -> str:
    return _BIDI_CONTROLS.sub("", text)


def visible_len(text: str) -> int:
    return len(strip_bidi(strip_markup(text)))


# ------------------------------------------------------------------ wrapping
def _is_dialogue(lines: list[str]) -> bool:
    return len(lines) >= 2 and sum(1 for ln in lines if strip_markup(ln).lstrip().startswith(("-", "–", "—"))) >= 2


def smart_wrap(text: str, max_chars: int = 42, max_lines: int = 2) -> str:
    """Re-wrap to at most ``max_lines`` lines of ~``max_chars`` visible characters.

    * Dialogue cues ("- A\\n- B") keep their speaker lines.
    * Never leaves a single-word orphan on the last line when it can be avoided.
    * Prefers breaking after punctuation, then the most balanced split.
    """
    text = strip_bidi(text).strip()
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    if not lines:
        return ""
    if _is_dialogue(lines) and len(lines) <= max_lines:
        return "\n".join(lines)
    flat = re.sub(r"\s+", " ", " ".join(lines)).strip()
    if visible_len(flat) <= max_chars or max_lines < 2:
        return flat
    words = flat.split(" ")
    n = len(words)
    if n < 2:
        return flat
    best_k, best_score = None, None
    for k in range(1, n):
        l1, l2 = " ".join(words[:k]), " ".join(words[k:])
        len1, len2 = visible_len(l1), visible_len(l2)
        score = float(max(len1, len2))
        overflow = max(0, len1 - max_chars) + max(0, len2 - max_chars)
        score += overflow * 100
        if n >= 3 and (n - k) == 1:
            score += 1000  # orphan tail
        if n >= 4 and k == 1:
            score += 500  # orphan head
        if strip_markup(words[k - 1]).endswith(_PUNCT_END):
            score -= 4
        # mild preference for the bottom line being the longer one (pyramid)
        if len2 >= len1:
            score -= 0.5
        if best_score is None or score < best_score:
            best_k, best_score = k, score
    assert best_k is not None
    first, second = " ".join(words[:best_k]), " ".join(words[best_k:])
    if max_lines > 2 and visible_len(second) > max_chars:
        second = smart_wrap(second, max_chars, max_lines - 1)
    return f"{first}\n{second}"


def has_orphan_tail(text: str) -> bool:
    lines = text.split("\n")
    return len(lines) >= 2 and len(strip_markup(lines[-1]).split()) == 1 and len(strip_markup(lines[0]).split()) > 1


# ------------------------------------------------------------------ bidi marks
def isolate_ltr(segment: str) -> str:
    return _LTR_RUN.sub(lambda m: f"{LRI}{m.group(0)}{PDI}", segment)


def add_rtl_marks(text: str) -> str:
    out_lines = []
    for line in strip_bidi(text).split("\n"):
        parts = _TAG_SPLIT.split(line)
        # re.split with a capture group puts the tags at odd indices
        rendered = "".join(p if i % 2 else isolate_ltr(p) for i, p in enumerate(parts))
        out_lines.append(RLM + rendered)
    return "\n".join(out_lines)


def format_text(text: str, target_lang: str, rtl_marks: bool = True, max_chars: int = 42, max_lines: int = 2) -> str:
    wrapped = smart_wrap(text, max_chars, max_lines)
    if rtl_marks and languages.is_rtl(target_lang):
        return add_rtl_marks(wrapped)
    return wrapped


_ASS_CHARSET = {"hebrew": 177, "arabic": 178, "cyrillic": 204, "greek": 161, "thai": 222, "han": 134, "kana": 128, "hangul": 129}


# ------------------------------------------------------------------ serialisation
@dataclass
class OutCue:
    start_ms: int
    end_ms: int
    text: str  # markup, already formatted for the profile
    prefix: str = ""
    style: str = "Default"


def ms_to_srt(ms: int) -> str:
    ms = max(0, int(ms))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(cues: Iterable[OutCue], bom: bool = False) -> str:
    blocks = []
    for i, c in enumerate(cues, start=1):
        blocks.append(f"{i}\n{ms_to_srt(c.start_ms)} --> {ms_to_srt(c.end_ms)}\n{c.text}\n")
    body = "\n".join(blocks)
    return ("\ufeff" if bom else "") + body


def write_ass(cues: Iterable[OutCue], target_lang: str, source: pysubs2.SSAFile | None = None) -> str:
    subs = pysubs2.SSAFile()
    if source is not None and source.format in ("ass", "ssa"):
        subs.info.update(source.info)
        subs.styles = {k: v.copy() for k, v in source.styles.items()}
    if "Default" not in subs.styles:
        subs.styles["Default"] = pysubs2.SSAStyle()
    default = subs.styles["Default"]
    if source is None or source.format not in ("ass", "ssa"):
        default.fontname = "Arial"
        default.fontsize = 22
        default.alignment = pysubs2.Alignment.BOTTOM_CENTER
        default.outline = 1.5
        default.shadow = 0.5
    charset = _ASS_CHARSET.get(languages.script(target_lang), 1)
    for style in subs.styles.values():
        style.encoding = charset
    if languages.is_rtl(target_lang) and (source is None or source.format not in ("ass", "ssa")):
        default.alignment = pysubs2.Alignment.BOTTOM_CENTER
    subs.info["Title"] = subs.info.get("Title", f"TransArr {languages.name(target_lang)}")
    for c in cues:
        style = c.style if c.style in subs.styles else "Default"
        subs.events.append(
            pysubs2.SSAEvent(start=c.start_ms, end=c.end_ms, text=c.prefix + markup_to_ass(c.text), style=style)
        )
    return subs.to_string("ass")
