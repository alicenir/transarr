"""Line wrapping, RTL/BiDi formatting and subtitle serialisation.

Every target gets: logical-order UTF-8, bidi controls stripped, balanced 2-line wrap without
single-word orphans, optional BOM.

RTL targets (Hebrew, Arabic, Persian, Urdu, Yiddish) are written in one of four ways, because players
disagree about who decides the direction of a line:

* ``strong`` (default): the whole line is embedded right to left (RLE…PDF) and names, numbers and codes
  inside it left to right (LRE…PDF). Reads correctly whether the player starts lines from the left or right.
* ``standard``: RLM plus LRI…PDI isolates. For players that already start Hebrew lines from the right.
* ``plain``: no invisible characters at all.
* ``flipped``: no invisible characters, pieces of the line reordered. Only for players that start every
  line from the left AND show the marks as boxes.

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
LRI, PDI = "\u2066", "\u2069"
RLE, LRE, PDF = "\u202b", "\u202a", "\u202c"
RTL_MODES = ("strong", "standard", "plain", "flipped")  # best first
_BIDI_CONTROLS = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069\u061c]")
_TAG_SPLIT = re.compile(r"(</?(?:i|b|u)>)", re.I)

_RTL_RANGE = r"\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFC"
_RTL_LETTER = re.compile(rf"[{_RTL_RANGE}]")
_LATIN_LETTER = re.compile(r"[A-Za-z\u00C0-\u024F]")
_EDGES = re.compile(rf"([^{_RTL_RANGE}\d]*)([{_RTL_RANGE}\d](?:.*[{_RTL_RANGE}\d])?)?(.*)", re.S)
_SIGNS = "-+\u2212\u00b1"
_CH = r"A-Za-z0-9\u00C0-\u024F"
# currency / sign / # / @ in front, letters and digits with inner punctuation, then %, °C, ++, # behind
_LTR_TOKEN = re.compile(
    rf"[{_SIGNS}]?[$€£₪¥#@]?[{_CH}](?:[{_CH}.,:/\-+%#&'’_@=?~°]*[{_CH}%°])?(?:\+\+?|#|%|°|[€£₪¥™®])?"
)
_MEASURE = re.compile(rf"[{_SIGNS}]\d[\d.,]*\s?[°%]")
_UNIT = re.compile(r"(?:[a-zµ]|AM\b|PM\b|MB\b|GB\b|TB\b|KB\b|Hz\b|MHz\b|GHz\b)")
_ABBREV = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|St|Jr|Sr|vs|No)$")
_LEADING_PUNCT = re.compile(r"^((?:<[ibu]>)*)\s*([.!?,]{1,3})(?=\s*[\u0590-\u08FF])", re.I)
_CLINGS = frozenset("את של על אל עם לא כי אם גם או מן בין לפני אחרי כל זה אני אתה הוא היא עד בלי ב ל ו ה ש".split())
_MIRROR = {"(": ")", ")": "(", "[": "]", "]": "[", "{": "}", "}": "{", "<": ">", ">": "<", "«": "»", "»": "«"}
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
        last, first = strip_markup(words[k - 1]), strip_markup(words[k])
        if last.endswith(_PUNCT_END):
            score -= 8 if last.endswith((".", "?", "!", "…")) else 6
        elif last in _CLINGS:
            score += 8  # 'את', 'של' belong to the word after them
        elif last[-1:].isascii() and last[-1:].isalnum() and first[:1].isascii() and first[:1].isalnum() and _has_rtl(flat):
            score += 20  # keep 'New York' together inside a Hebrew line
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


# ------------------------------------------------------------------ bidi
def _split_tags(line: str) -> list[str]:
    """Text at even indices, <i>/<b>/<u> tags at odd ones."""
    return _TAG_SPLIT.split(line)


def _has_rtl(text: str) -> bool:
    return bool(_RTL_LETTER.search(text))


def _ltr_runs(segment: str, line_start: bool) -> list[tuple[int, int]]:
    """Spans that must read left to right inside a right-to-left line: names, numbers, codes."""
    spans: list[tuple[int, int]] = []
    for m in _LTR_TOKEN.finditer(segment):
        start, end = m.span()
        if m.group(0)[0] in _SIGNS:
            before = segment[:start]
            # 'ב-5' is a prefix and '- 5' a speaker dash; ' -5°C' is a minus sign
            is_sign = before.endswith((" ", "(", "\t")) or (not before and not (line_start and not _MEASURE.match(m.group(0))))
            if not is_sign:
                start += 1
        if spans:
            prev_start, prev_end = spans[-1]
            gap, prev, cur = segment[prev_end:start], segment[prev_start:prev_end], segment[start:end]
            last_word = prev.split()[-1]
            if gap and (not gap.strip(" \t") or (gap.startswith(". ") and _ABBREV.search(prev))):
                # 'New York', 'Route 66', '050 123 4567', '10 km' belong together; '1998 NASA' does not
                number_then_name = last_word[-1:].isdigit() and not last_word[:1].isalpha() and cur[:1].isalpha() and not _UNIT.match(cur)
                if not number_then_name:
                    spans[-1] = (prev_start, end)
                    continue
        spans.append((start, end))
    return spans


def _wrap_runs(line: str, opening: str, closing: str) -> str:
    out, seen_text = [], False
    for i, part in enumerate(_split_tags(line)):
        if i % 2:
            out.append(part)
            continue
        pos = 0
        for start, end in _ltr_runs(part, not seen_text):
            out += [part[pos:start], opening, part[start:end], closing]
            pos = end
        out.append(part[pos:])
        seen_text = seen_text or bool(part)
    return "".join(out)


def isolate_ltr(segment: str) -> str:
    return _wrap_runs(segment, LRI, PDI)


def fix_punctuation(line: str) -> str:
    """Undo the old habit of typing the full stop first ('.שלום') so it looks right in broken players."""
    if not _has_rtl(line):
        return line
    m = _LEADING_PUNCT.match(line)
    if not m or strip_markup(line).rstrip().endswith((".", "!", "?", "…", ",")):
        return line
    rest = m.group(1) + line[m.end():]
    tail = re.search(r"((?:</[ibu]>)*)\s*$", rest, re.I)
    cut = tail.start() if tail else len(rest)
    return rest[:cut] + m.group(2) + rest[cut:].rstrip()


def _flip_line(line: str) -> str:
    """Last resort for players that start every line from the left AND show the marks as boxes.

    Splits the line at Latin words, writes the pieces in reverse and moves the punctuation at the edges of
    each piece to its other side. A few lines (a number before Hebrew) cannot be right without marks.
    """
    text = strip_markup(line)
    pieces: list[str] = []
    pos = 0
    for start, end in [*(r for r in _ltr_runs(text, True) if _LATIN_LETTER.search(text[slice(*r)])), (len(text), len(text))]:
        m = _EDGES.match(text[pos:start])
        assert m is not None
        lead, core, tail = ("", "", m.group(1)) if not m.group(2) else m.groups()
        pieces.append("".join(_MIRROR.get(c, c) for c in reversed(tail)) + core
                      + "".join(_MIRROR.get(c, c) for c in reversed(lead)))
        pieces.append(text[start:end])
        pos = end
    flipped = "".join(reversed(pieces))
    tags = [p for i, p in enumerate(_split_tags(line)) if i % 2]
    if len(tags) == 2 and line.lower().startswith(tags[0].lower()) and line.lower().endswith(tags[1].lower()):
        return f"{tags[0]}{flipped}{tags[1]}"
    return flipped


def mark_line(line: str, mode: str = "strong") -> str:
    line = fix_punctuation(strip_bidi(line).strip())
    if not line or mode == "plain":
        return line
    plain = strip_markup(line)
    if not _has_rtl(plain) and _LATIN_LETTER.search(plain):
        return line if mode == "flipped" else f"{LRE}{line}{PDF}" if mode == "strong" else f"{LRI}{line}{PDI}"
    if mode == "flipped":
        return _flip_line(line)
    if mode == "standard":
        return RLM + _wrap_runs(line, LRI, PDI)
    # the RLM keeps two neighbours such as "3, 2" from joining into one left-to-right block
    return RLE + _wrap_runs(line, LRE, PDF + RLM) + PDF


def add_rtl_marks(text: str, mode: str = "strong") -> str:
    return "\n".join(mark_line(ln, mode) for ln in text.split("\n"))


# ------------------------------------------------------------------ repairing a file that is already there
_TIMECODE = re.compile(r"^\s*\d+:\d\d:\d\d[,.]\d+\s*-->")
_OPENING = re.compile(r"^((?:\s*(?:\{[^}]*\}|<[^/>][^>]*>))*)\s*")
_CLOSING = re.compile(r"\s*((?:</[^>]+>\s*)*)$")
_PUNCT_BEFORE_TAG = re.compile(r"^([.?!,:;]+)((?:<[^/>][^>]*>)+)")
_STARTS_WITH_END = re.compile(rf"^[\"'\-\u2013]*(?!\.\.)[.?!,:;][\"'\-\u2013\s]*[{_RTL_RANGE}]")
_ENDS_WITH_END = re.compile(r"[.?!,:;\u2026][\"'\s]*$")


def typed_backwards(lines: list[str]) -> bool:
    """The full stops and question marks were typed at the start of the lines, for players that start from the left.

    Judged over the whole file: a single line that starts with a full stop is only a slip.
    """
    plain = [strip_markup(strip_bidi(ln)).strip() for ln in lines]
    starts = sum(1 for ln in plain if _STARTS_WITH_END.match(ln))
    ends = sum(1 for ln in plain if _ENDS_WITH_END.search(ln))
    return starts >= 3 and starts > 2 * ends


def repair_srt(text: str, mode: str = "strong") -> str:
    """The same SubRip file with today's direction marks. Words, line breaks, numbers and times stay as they are."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    spoken = [i for i, ln in enumerate(lines) if _has_rtl(ln) and not _TIMECODE.match(ln)]
    backwards = typed_backwards([lines[i] for i in spoken])
    for i in spoken:
        line = _PUNCT_BEFORE_TAG.sub(r"\2\1", strip_bidi(lines[i]).strip())
        opening = _OPENING.match(line).group(1)  # type: ignore[union-attr]
        rest = line[_OPENING.match(line).end():]  # type: ignore[union-attr]
        closing = _CLOSING.search(rest).group(1)  # type: ignore[union-attr]
        core = rest[: _CLOSING.search(rest).start()]  # type: ignore[union-attr]
        if "<" in core or "{" in core:  # a tag in the middle of the line: only the direction of the whole is safe to set
            core = f"{RLE}{core}{PDF}" if mode == "strong" else RLM + core if mode == "standard" else core
        else:
            core = mark_line(_flip_line(core) if backwards else core, mode)
        lines[i] = f"{opening}{core}{closing}"
    return "\n".join(lines)


def format_text(text: str, target_lang: str, mode: str = "strong", max_chars: int = 42, max_lines: int = 2) -> str:
    wrapped = smart_wrap(text, max_chars, max_lines)
    return add_rtl_marks(wrapped, mode) if languages.is_rtl(target_lang) else wrapped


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
