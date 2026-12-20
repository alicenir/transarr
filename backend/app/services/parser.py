"""Subtitle parsing (SRT/ASS/SSA/VTT via pysubs2), inline-tag normalisation and SDH handling.

Internal cue text uses a tiny HTML-ish markup: <i> <b> <u> plus '\n' line breaks. Any other
ASS override tag found at the very start of an event (e.g. {\\an8}, {\\pos(..)}) is kept in
``prefix`` and re-applied verbatim on ASS output so positioning survives translation.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pysubs2

SUB_EXTS = {".srt", ".ass", ".ssa", ".vtt", ".sub"}
VIDEO_EXTS = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".wmv", ".ts", ".m2ts", ".webm", ".mpg", ".mpeg"}
LANG_SUFFIX_TOKENS = {
    "forced", "sdh", "hi", "cc", "default", "full", "signs",
}

HE_CODES = {"he", "heb", "iw", "he-il", "hebrew"}


def normalize_lang(code: str | None) -> str | None:
    """Normalise language codes; all Hebrew variants collapse to 'he'."""
    if not code:
        return None
    c = code.strip().lower().replace("_", "-")
    if c in HE_CODES:
        return "he"
    aliases = {
        "eng": "en", "english": "en", "spa": "es", "fre": "fr", "fra": "fr", "ger": "de", "deu": "de",
        "ita": "it", "por": "pt", "rus": "ru", "ara": "ar", "jpn": "ja", "kor": "ko", "chi": "zh",
        "zho": "zh", "tur": "tr", "dut": "nl", "nld": "nl", "pol": "pl", "swe": "sv", "ukr": "uk",
    }
    if c in aliases:
        return aliases[c]
    return c.split("-")[0] if "-" in c else c


@dataclass
class ParsedCue:
    index: int  # 1-based, stable id used in LLM batches
    start_ms: int
    end_ms: int
    text: str  # normalised markup
    prefix: str = ""  # leading ASS override block(s) not representable in markup
    style: str = "Default"
    is_sdh: bool = False  # contains any SDH annotation
    is_pure_sdh: bool = False  # nothing but SDH annotation

    @property
    def duration_ms(self) -> int:
        return max(0, self.end_ms - self.start_ms)


@dataclass
class ParsedSubtitle:
    cues: list[ParsedCue]
    format: str
    source: pysubs2.SSAFile | None = field(default=None, repr=False)


# ------------------------------------------------------------------ markup conversion
_OVERRIDE_RE = re.compile(r"\{([^}]*)\}")
_TAG_IN_BLOCK = re.compile(r"\\(i|b|u)(\d+)?")
_MARKUP_TAG = re.compile(r"</?(?:i|b|u)>", re.I)


def ass_to_markup(text: str) -> tuple[str, str]:
    """Convert pysubs2 ASS text to (markup, prefix)."""
    prefix_parts: list[str] = []
    out: list[str] = []
    pos = 0
    at_start = True
    for m in _OVERRIDE_RE.finditer(text):
        chunk = text[pos : m.start()]
        if chunk:
            out.append(chunk)
            at_start = False
        block = m.group(1)
        emitted = []
        leftover = block
        for t in _TAG_IN_BLOCK.finditer(block):
            name, val = t.group(1), t.group(2)
            on = val is None or val not in ("0",)
            emitted.append(f"<{name}>" if on else f"</{name}>")
            leftover = leftover.replace(t.group(0), "", 1)
        out.extend(emitted)
        if at_start and leftover.strip("\\ "):
            prefix_parts.append("{" + leftover + "}")
        pos = m.end()
    out.append(text[pos:])
    markup = "".join(out).replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
    return balance_tags(markup.strip()), "".join(prefix_parts)


def markup_to_ass(text: str) -> str:
    rep = {"<i>": r"{\i1}", "</i>": r"{\i0}", "<b>": r"{\b1}", "</b>": r"{\b0}", "<u>": r"{\u1}", "</u>": r"{\u0}"}
    out = _MARKUP_TAG.sub(lambda m: rep[m.group(0).lower()], text)
    return out.replace("\n", r"\N")


def balance_tags(text: str) -> str:
    """Drop stray closers, close unclosed openers, remove empty pairs."""
    stack: list[str] = []
    out: list[str] = []
    pos = 0
    for m in _MARKUP_TAG.finditer(text):
        out.append(text[pos : m.start()])
        tag = m.group(0).lower()
        name = tag.strip("</>")
        if tag.startswith("</"):
            if name in stack:
                # close intermediate tags too
                while stack:
                    top = stack.pop()
                    out.append(f"</{top}>")
                    if top == name:
                        break
            # else: stray closer -> drop
        else:
            if name not in stack:
                stack.append(name)
                out.append(tag)
        pos = m.end()
    out.append(text[pos:])
    while stack:
        out.append(f"</{stack.pop()}>")
    result = "".join(out)
    prev = None
    while prev != result:
        prev = result
        result = re.sub(r"<(i|b|u)>(\s*)</\1>", r"\2", result)
    return result


def strip_markup(text: str) -> str:
    return _MARKUP_TAG.sub("", text)


def alpha_count(text: str) -> int:
    return sum(1 for ch in strip_markup(text) if ch.isalpha())


# ------------------------------------------------------------------ SDH
_SDH_BRACKETS = re.compile(r"\[[^\]\n]*\]|\([^)\n]*\)|\{[^}\n]*\}")
_SPEAKER = re.compile(r"^(\s*(?:<[ibu]>)*\s*-?\s*)([A-Z][A-Z0-9 .'\-#]{0,30}[A-Z0-9])\s*:\s*", re.M)


def has_sdh(text: str) -> bool:
    plain = strip_markup(text)
    if _SDH_BRACKETS.search(plain):
        return True
    for m in _SPEAKER.finditer(plain):
        name = m.group(2)
        # avoid times like "10:30" and single-letter "A:" ambiguity
        if any(ch.isalpha() for ch in name) and len(name) >= 2:
            return True
    return False


def strip_sdh(text: str) -> str:
    out = _SDH_BRACKETS.sub("", text)
    # bracketed content may straddle tags, e.g. "<i>[door opens]</i>" -> handled above since tags kept
    out = _SPEAKER.sub(lambda m: m.group(1), out)
    lines = []
    for line in out.split("\n"):
        line = re.sub(r"[ \t]{2,}", " ", line).strip()
        if not strip_markup(line).strip(" -–—:"):
            continue
        lines.append(line)
    return balance_tags("\n".join(lines))


def is_pure_sdh(text: str) -> bool:
    if not has_sdh(text):
        return False
    return alpha_count(strip_sdh(text)) == 0


# ------------------------------------------------------------------ load
def parse_subtitle_text(content: str, fmt: str | None = None) -> ParsedSubtitle:
    content = content.lstrip("\ufeff")
    subs = pysubs2.SSAFile.from_string(content, format_=fmt) if fmt else pysubs2.SSAFile.from_string(content)
    return _from_ssafile(subs)


def parse_subtitle_file(path: str | Path) -> ParsedSubtitle:
    path = Path(path)
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1255", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    fmt = {".srt": "srt", ".ass": "ass", ".ssa": "ssa", ".vtt": "vtt"}.get(path.suffix.lower())
    return parse_subtitle_text(text, fmt)


def _from_ssafile(subs: pysubs2.SSAFile) -> ParsedSubtitle:
    cues: list[ParsedCue] = []
    events = [e for e in subs.events if not e.is_comment and not getattr(e, "is_drawing", False)]
    events.sort(key=lambda e: (e.start, e.end))
    for e in events:
        markup, prefix = ass_to_markup(e.text)
        if not strip_markup(markup).strip():
            continue
        sdh = has_sdh(markup)
        cues.append(
            ParsedCue(
                index=len(cues) + 1,
                start_ms=int(e.start),
                end_ms=int(e.end),
                text=markup,
                prefix=prefix,
                style=e.style,
                is_sdh=sdh,
                is_pure_sdh=sdh and alpha_count(strip_sdh(markup)) == 0,
            )
        )
    return ParsedSubtitle(cues=cues, format=subs.format or "srt", source=subs)


# ------------------------------------------------------------------ SDH mode
def apply_sdh_mode(cues: list[ParsedCue], mode: str) -> list[ParsedCue]:
    """Return the cues that remain in the output, with text adjusted for the SDH mode.

    translate  : keep everything verbatim (annotations get translated too)
    strip_tags : remove [..] (..) SPEAKER: annotations; drop cues left with no text
    skip       : drop pure-SDH cues, keep mixed cues verbatim
    """
    if mode == "translate":
        return list(cues)
    kept: list[ParsedCue] = []
    for c in cues:
        if mode == "skip":
            if c.is_pure_sdh:
                continue
            kept.append(c)
        elif mode == "strip_tags":
            if not c.is_sdh:
                kept.append(c)
                continue
            stripped = strip_sdh(c.text)
            if not strip_markup(stripped).strip():
                continue
            kept.append(
                ParsedCue(c.index, c.start_ms, c.end_ms, stripped, c.prefix, c.style, is_sdh=False, is_pure_sdh=False)
            )
        else:
            raise ValueError(f"unknown sdh_mode {mode!r}")
    return kept


def needs_translation(text: str) -> bool:
    """Cues with no letters (e.g. '♪', '...', '1984') pass through untouched."""
    return alpha_count(text) > 0


# ------------------------------------------------------------------ paths
def strip_lang_suffix(stem: str) -> str:
    """'Movie.2020.en.forced' -> 'Movie.2020'."""
    parts = stem.split(".")
    # only strip known language codes / flags, so a title token like "Up" survives
    while len(parts) > 1 and (parts[-1].lower() in LANG_SUFFIX_TOKENS or parts[-1].lower() in _KNOWN_CODES):
        parts.pop()
    return ".".join(parts)


_KNOWN_CODES = {
    "en", "eng", "he", "heb", "iw", "he-il", "es", "spa", "fr", "fre", "fra", "de", "ger", "deu", "it", "ita",
    "pt", "por", "pt-br", "ru", "rus", "ar", "ara", "ja", "jpn", "ko", "kor", "zh", "chi", "zho", "tr", "tur",
    "nl", "dut", "pl", "pol", "sv", "swe", "uk", "ukr", "en-us", "en-gb", "und",
}


def derive_output_path(source_path: str | Path, profile: str = "rtl_marks", video_path: str | Path | None = None) -> Path:
    base = Path(video_path) if video_path else Path(source_path)
    ext = ".he.ass" if profile == "ass_rtl" else ".he.srt"
    if base.suffix.lower() in VIDEO_EXTS:
        return base.with_name(base.stem + ext)
    stem = strip_lang_suffix(base.stem)
    return base.with_name(stem + ext)


def find_sidecar_subs(video_path: str | Path) -> list[Path]:
    """All sidecar subtitle files that belong to a video (same stem prefix)."""
    vp = Path(video_path)
    if not vp.parent.exists():
        return []
    out = []
    for p in vp.parent.iterdir():
        if p.suffix.lower() in SUB_EXTS and p.name.startswith(vp.stem + "."):
            out.append(p)
    return sorted(out)


def sidecar_lang(sub_path: Path, video_stem: str) -> str | None:
    rest = sub_path.name[len(video_stem) :].strip(".")
    tokens = [t.lower() for t in rest.split(".")[:-1]]  # drop extension
    for t in tokens:
        if t in LANG_SUFFIX_TOKENS:
            continue
        n = normalize_lang(t)
        if n and (t in _KNOWN_CODES or n == "he"):
            return n
    return None


def is_valid_hebrew_sub(path: str | Path, min_ratio: float = 0.5) -> bool:
    """A Hebrew sidecar counts as valid when it parses, has cues and is mostly Hebrew letters."""
    p = Path(path)
    try:
        if not p.is_file() or p.stat().st_size < 20:
            return False
        sub = parse_subtitle_file(p)
    except Exception:
        return False
    if not sub.cues:
        return False
    letters = heb = 0
    for c in sub.cues[:200]:
        for ch in strip_markup(c.text):
            if ch.isalpha():
                letters += 1
                if "\u05d0" <= ch <= "\u05ea":
                    heb += 1
    return letters > 0 and heb / letters >= min_ratio


def existing_hebrew_sub(video_path: str | Path) -> Path | None:
    """Return a valid sidecar .he/.heb/.iw subtitle for the video, if any."""
    vp = Path(video_path)
    for sub in find_sidecar_subs(vp):
        if sidecar_lang(sub, vp.stem) == "he" and is_valid_hebrew_sub(sub):
            return sub
    return None


def pick_source_sidecar(video_path: str | Path) -> Path | None:
    """Best non-Hebrew text sidecar: English full > other full > English SDH > anything; forced last."""
    vp = Path(video_path)
    ranked: list[tuple[int, Path]] = []
    for sub in find_sidecar_subs(vp):
        lang = sidecar_lang(sub, vp.stem)
        if lang == "he":
            continue
        flags = {t.lower() for t in sub.name[len(vp.stem):].split(".")}
        score = 0
        if lang == "en":
            score += 10
        elif lang is None:
            score += 4
        else:
            score += 6
        if "forced" in flags:
            score -= 20
        if flags & {"sdh", "hi", "cc"}:
            score -= 3
        if sub.suffix.lower() == ".srt":
            score += 1
        ranked.append((score, sub))
    if not ranked:
        return None
    ranked.sort(key=lambda x: (-x[0], str(x[1])))
    return ranked[0][1]
