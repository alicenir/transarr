"""Subtitle parsing (SRT/ASS/SSA/VTT via pysubs2), inline-tag normalisation and SDH handling.

Internal cue text uses a tiny HTML-ish markup: <i> <b> <u> plus '\n' line breaks. Any other
ASS override tag found at the very start of an event (e.g. {\\an8}, {\\pos(..)}) is kept in
``prefix`` and re-applied verbatim on ASS output so positioning survives translation.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import pysubs2

from .. import languages

SUB_EXTS = {".srt", ".ass", ".ssa", ".vtt"}
VIDEO_EXTS = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".wmv", ".ts", ".m2ts", ".webm", ".mpg", ".mpeg"}


def normalize_lang(code: str | None) -> str | None:
    """Normalise any language code/name (he, heb, iw, he-IL, Hebrew -> 'he'); None if unknown."""
    return languages.normalize(code)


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


def strip_tags(text: str) -> str:
    """Plain text: no <i>, {\\i1} or {...} overrides."""
    return _MARKUP_TAG.sub("", _OVERRIDE_RE.sub("", text))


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


_LEGACY_ENCODINGS = ("cp1255", "cp1256", "cp1251", "cp1253", "cp1252")
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


def _single_script_score(text: str) -> float:
    """Share of words containing non-ASCII letters that are written in one script only.

    Wrong codepages produce mixed-script words ('caf' + Hebrew letter for French 'café').
    """
    words = [w for w in _WORD.findall(text) if any(ord(ch) > 127 for ch in w)]
    if not words:
        return 1.0
    good = 0
    for w in words[:2000]:
        scripts = {languages.script_of_char(ch) for ch in w}
        if len(scripts) == 1 and not _implausible(w):
            good += 1
    return good / min(len(words), 2000)


_HE_FINALS = set("ךםןףץ")


def _implausible(word: str) -> bool:
    """Wrong-codepage tells: a word starting with a combining mark (Hebrew points decoded from
    Cyrillic bytes) or a Hebrew final letter in the middle of a word."""
    if unicodedata.category(word[0]).startswith("M"):
        return True
    return any(ch in _HE_FINALS for ch in word[:-1])


def decode_subtitle_bytes(raw: bytes) -> str:
    """UTF-8 / UTF-16 (BOM) first, then the legacy codepage whose words look most coherent.

    Ties go to the earlier codepage, so cp1255 Hebrew (which also decodes as Latin-1 garbage)
    wins over cp1252.
    """
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    best, best_score = None, -1.0
    for enc in _LEGACY_ENCODINGS:
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        score = _single_script_score(text)
        if score > best_score + 1e-9:
            best, best_score = text, score
    return best if best is not None else raw.decode("latin-1")


def parse_subtitle_file(path: str | Path) -> ParsedSubtitle:
    path = Path(path)
    text = decode_subtitle_bytes(path.read_bytes())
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


# ------------------------------------------------------------------ sidecar naming
CAPTION_TOKENS = {"sdh": "sdh", "cc": "sdh", "hi": "sdh", "forced": "forced", "foreign": "forced", "dual": "dual"}
IGNORED_TOKENS = {"default", "full", "signs", "songs", "dialogue", "complete", "ocr"}


@dataclass
class SidecarName:
    lang: str | None
    caption: str  # none|sdh|forced|dual (two languages in one file)
    tags: list[str]  # unrecognised tokens, e.g. "transarr", "lingarr"


def parse_sidecar_name(sub_path: str | Path, video_stem: str) -> SidecarName:
    """'Movie.en.sdh.srt' -> (en, sdh). 'Movie.he.transarr.srt' -> (he, none, [transarr]).

    A lone 'hi' is Hindi; next to another language code it means hearing-impaired.
    """
    p = Path(sub_path)
    rest = p.name[len(video_stem):] if p.name.startswith(video_stem) else p.name
    tokens = [t for t in rest.split(".")[:-1] if t]  # drop extension
    if rest == p.name and tokens:
        tokens = tokens[1:]  # not prefixed by the video stem: first token is the base name
    lang: str | None = None
    caption = "none"
    tags: list[str] = []
    langs_in_name = [t for t in tokens if languages.normalize(t) and t.lower() != "hi"]
    for t in tokens:
        tl = t.lower()
        if tl == "hi" and not langs_in_name and lang is None:
            lang = "hi"
            continue
        if tl in CAPTION_TOKENS:
            if caption == "none" or CAPTION_TOKENS[tl] in ("forced", "dual"):
                caption = CAPTION_TOKENS[tl]
            continue
        if tl in IGNORED_TOKENS:
            continue
        code = languages.normalize(t)
        if code and lang is None:
            lang = code
            continue
        if not tl.isdigit():
            tags.append(tl)
    return SidecarName(lang, caption, tags)


def strip_lang_suffix(stem: str) -> str:
    """'Movie.2020.en.forced' -> 'Movie.2020' (only known language/caption tokens are removed)."""
    parts = stem.split(".")
    while len(parts) > 1:
        t = parts[-1].lower()
        if t in CAPTION_TOKENS or t in IGNORED_TOKENS or languages.normalize(t):
            parts.pop()
        else:
            break
    return ".".join(parts)


def derive_output_path(
    source_path: str | Path,
    target_lang: str,
    tag: str | None = None,
    ext: str = ".srt",
    video_path: str | Path | None = None,
    hearing_impaired: bool = False,
    forced: bool = False,
) -> Path:
    """Output next to the video: '<video stem>.<lang>[.hi][.<tag>]<ext>'.

    '.hi' marks a subtitle with sound descriptions for the hard of hearing, as players and Plex expect;
    '.forced' one that only has the lines in a foreign language."""
    base = Path(video_path) if video_path else Path(source_path)
    if base.suffix.lower() in VIDEO_EXTS:
        stem = base.stem
    else:
        stem = strip_lang_suffix(base.stem)
        # a tag left over from an earlier translation ('x.en.lingarr') is not part of the name
        if tag and stem.lower().endswith("." + tag.lower()):
            stem = strip_lang_suffix(stem[: -len(tag) - 1])
    caption = ".forced" if forced else ".hi" if hearing_impaired else ""
    suffix = f".{target_lang}{caption}" + (f".{tag}" if tag else "") + ext
    return base.with_name(stem + suffix)


def sub_folders(video: Path) -> list[Path]:
    return [video.parent] + [video.parent / d for d in ("Subs", "subs", "Subtitles", "subtitles")]


def is_sidecar(name: str, video_stem: str) -> bool:
    return Path(name).suffix.lower() in SUB_EXTS and name.startswith(video_stem + ".") and not name.startswith(".")


def find_sidecar_subs(video_path: str | Path) -> list[Path]:
    """Sidecar subtitle files that belong to a video: same folder (or a Subs/ folder), same stem."""
    vp = Path(video_path)
    out: list[Path] = []
    for d in sub_folders(vp):
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        for p in entries:
            if is_sidecar(p.name, vp.stem):
                out.append(p)
    return sorted(set(out))


def subtitle_script_ratio(path: str | Path, lang: str, max_cues: int = 200) -> float | None:
    """Share of letters in the file written in ``lang``'s script; None when unreadable/empty."""
    p = Path(path)
    try:
        if not p.is_file() or p.stat().st_size < 20:
            return None
        sub = parse_subtitle_file(p)
    except Exception:
        return None
    if not sub.cues:
        return None
    blob = " ".join(strip_markup(c.text) for c in sub.cues[:max_cues])
    if not languages.letters(blob):
        return None
    return languages.script_ratio(blob, languages.script(lang))


def is_valid_sub_for(path: str | Path, lang: str, min_ratio: float = 0.5) -> bool:
    """A subtitle labelled ``lang`` really is in that language (script check for non-Latin scripts).

    Latin-script languages cannot be told apart by script, so for them a parseable file is enough.
    """
    ratio = subtitle_script_ratio(path, lang)
    if ratio is None:
        return False
    if languages.script(lang) == "latin":
        return True
    return ratio >= min_ratio
