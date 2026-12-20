"""Language catalog: names, scripts, direction and code normalisation. Pure, no I/O.

Codes are lowercase ISO 639-1 ("he", "en"), optionally with a region/script that matters for
subtitles ("pt-br", "es-419", "zh-hant"). Everything that reads a code from the outside world
(filenames, ffprobe tags, *arr language names, user settings) goes through ``normalize``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Language:
    code: str
    name: str
    script: str  # latin|hebrew|arabic|cyrillic|greek|han|kana|hangul|thai|devanagari|...
    rtl: bool = False


_RAW: list[tuple[str, str, str]] = [
    ("he", "Hebrew", "hebrew"), ("ar", "Arabic", "arabic"), ("fa", "Persian", "arabic"),
    ("ur", "Urdu", "arabic"), ("yi", "Yiddish", "hebrew"), ("ps", "Pashto", "arabic"),
    ("ku", "Kurdish", "arabic"),
    ("en", "English", "latin"), ("es", "Spanish", "latin"), ("es-419", "Spanish (Latin America)", "latin"),
    ("fr", "French", "latin"), ("de", "German", "latin"), ("it", "Italian", "latin"),
    ("pt", "Portuguese", "latin"), ("pt-br", "Portuguese (Brazil)", "latin"), ("nl", "Dutch", "latin"),
    ("sv", "Swedish", "latin"), ("da", "Danish", "latin"), ("no", "Norwegian", "latin"),
    ("nb", "Norwegian Bokmål", "latin"), ("fi", "Finnish", "latin"), ("is", "Icelandic", "latin"),
    ("pl", "Polish", "latin"), ("cs", "Czech", "latin"), ("sk", "Slovak", "latin"),
    ("sl", "Slovenian", "latin"), ("hr", "Croatian", "latin"), ("bs", "Bosnian", "latin"),
    ("ro", "Romanian", "latin"), ("hu", "Hungarian", "latin"), ("tr", "Turkish", "latin"),
    ("lt", "Lithuanian", "latin"), ("lv", "Latvian", "latin"), ("et", "Estonian", "latin"),
    ("sq", "Albanian", "latin"), ("ca", "Catalan", "latin"), ("eu", "Basque", "latin"),
    ("gl", "Galician", "latin"), ("ga", "Irish", "latin"), ("cy", "Welsh", "latin"),
    ("mt", "Maltese", "latin"), ("vi", "Vietnamese", "latin"), ("id", "Indonesian", "latin"),
    ("ms", "Malay", "latin"), ("tl", "Filipino", "latin"), ("sw", "Swahili", "latin"),
    ("af", "Afrikaans", "latin"), ("eo", "Esperanto", "latin"), ("la", "Latin", "latin"),
    ("ru", "Russian", "cyrillic"), ("uk", "Ukrainian", "cyrillic"), ("bg", "Bulgarian", "cyrillic"),
    ("sr", "Serbian", "cyrillic"), ("mk", "Macedonian", "cyrillic"), ("be", "Belarusian", "cyrillic"),
    ("kk", "Kazakh", "cyrillic"), ("mn", "Mongolian", "cyrillic"),
    ("el", "Greek", "greek"), ("hy", "Armenian", "armenian"), ("ka", "Georgian", "georgian"),
    ("zh", "Chinese", "han"), ("zh-hans", "Chinese (Simplified)", "han"),
    ("zh-hant", "Chinese (Traditional)", "han"), ("ja", "Japanese", "kana"), ("ko", "Korean", "hangul"),
    ("th", "Thai", "thai"), ("hi", "Hindi", "devanagari"), ("mr", "Marathi", "devanagari"),
    ("ne", "Nepali", "devanagari"), ("bn", "Bengali", "bengali"), ("ta", "Tamil", "tamil"),
    ("te", "Telugu", "telugu"), ("ml", "Malayalam", "malayalam"), ("kn", "Kannada", "kannada"),
    ("gu", "Gujarati", "gujarati"), ("pa", "Punjabi", "gurmukhi"), ("si", "Sinhala", "sinhala"),
    ("km", "Khmer", "khmer"), ("lo", "Lao", "lao"), ("my", "Burmese", "myanmar"), ("am", "Amharic", "ethiopic"),
]
_RTL_SCRIPTS = {"hebrew", "arabic"}

LANGUAGES: dict[str, Language] = {
    code: Language(code, name, script, script in _RTL_SCRIPTS) for code, name, script in _RAW
}

# ISO 639-2 (B and T), common names and legacy codes -> catalog code
_ALIASES: dict[str, str] = {
    "heb": "he", "iw": "he", "hebrew": "he", "he-il": "he", "ivrit": "he",
    "ara": "ar", "arabic": "ar", "per": "fa", "fas": "fa", "persian": "fa", "farsi": "fa", "urd": "ur",
    "yid": "yi", "eng": "en", "english": "en", "en-us": "en", "en-gb": "en", "en-au": "en", "en-ca": "en",
    "spa": "es", "spanish": "es", "es-es": "es", "es-mx": "es-419", "es-la": "es-419", "lat": "es-419",
    "latino": "es-419", "fre": "fr", "fra": "fr", "french": "fr", "fr-fr": "fr", "fr-ca": "fr",
    "ger": "de", "deu": "de", "german": "de", "ita": "it", "italian": "it",
    "por": "pt", "portuguese": "pt", "pt-pt": "pt", "pob": "pt-br", "pb": "pt-br", "brazilian": "pt-br",
    "dut": "nl", "nld": "nl", "dutch": "nl", "swe": "sv", "swedish": "sv", "dan": "da", "danish": "da",
    "nor": "no", "norwegian": "no", "nob": "nb", "nno": "no", "fin": "fi", "finnish": "fi", "ice": "is",
    "isl": "is", "pol": "pl", "polish": "pl", "cze": "cs", "ces": "cs", "czech": "cs", "slo": "sk",
    "slk": "sk", "slv": "sl", "hrv": "hr", "scr": "hr", "croatian": "hr", "bos": "bs", "rum": "ro",
    "ron": "ro", "romanian": "ro", "hun": "hu", "hungarian": "hu", "tur": "tr", "turkish": "tr",
    "lit": "lt", "lav": "lv", "est": "et", "alb": "sq", "sqi": "sq", "cat": "ca", "baq": "eu", "eus": "eu",
    "glg": "gl", "gle": "ga", "wel": "cy", "cym": "cy", "vie": "vi", "vietnamese": "vi", "ind": "id",
    "indonesian": "id", "may": "ms", "msa": "ms", "fil": "tl", "tgl": "tl", "swa": "sw", "afr": "af",
    "rus": "ru", "russian": "ru", "ukr": "uk", "ukrainian": "uk", "bul": "bg", "bulgarian": "bg",
    "srp": "sr", "scc": "sr", "serbian": "sr", "mac": "mk", "mkd": "mk", "bel": "be", "kaz": "kk",
    "mon": "mn", "gre": "el", "ell": "el", "greek": "el", "arm": "hy", "hye": "hy", "geo": "ka", "kat": "ka",
    "chi": "zh", "zho": "zh", "chinese": "zh", "zh-cn": "zh-hans", "chs": "zh-hans", "zh-sg": "zh-hans",
    "zh-tw": "zh-hant", "zh-hk": "zh-hant", "cht": "zh-hant", "jpn": "ja", "japanese": "ja",
    "kor": "ko", "korean": "ko", "tha": "th", "thai": "th", "hin": "hi", "hindi": "hi", "mar": "mr",
    "nep": "ne", "ben": "bn", "tam": "ta", "tel": "te", "mal": "ml", "kan": "kn", "guj": "gu", "pan": "pa",
    "sin": "si", "khm": "km", "lao": "lo", "bur": "my", "mya": "my", "amh": "am",
}

UNKNOWN = {"und", "unk", "unknown", "mis", "mul", "zxx", "xx"}


def normalize(code: str | None) -> str | None:
    """Map any code/name we meet to a catalog code, or None when unknown."""
    if not code:
        return None
    c = str(code).strip().lower().replace("_", "-")
    if not c or c in UNKNOWN:
        return None
    if c in LANGUAGES:
        return c
    if c in _ALIASES:
        return _ALIASES[c]
    if "-" in c:
        base = c.split("-", 1)[0]
        base = _ALIASES.get(base, base)
        if base in LANGUAGES:
            return base
    return None


def get(code: str | None) -> Language | None:
    n = normalize(code)
    return LANGUAGES.get(n) if n else None


def name(code: str | None) -> str:
    lang = get(code)
    return lang.name if lang else (code or "Unknown")


def base(code: str | None) -> str | None:
    n = normalize(code)
    if not n:
        return None
    b = n.split("-", 1)[0]
    return "no" if b == "nb" else b


def same_language(a: str | None, b: str | None) -> bool:
    """'pt-br' matches 'pt'; 'nb' matches 'no'."""
    return bool(a) and bool(b) and base(a) == base(b)


def script(code: str | None) -> str:
    lang = get(code)
    return lang.script if lang else "latin"


def is_rtl(code: str | None) -> bool:
    lang = get(code)
    return bool(lang and lang.rtl)


# --------------------------------------------------------------------------- script checks

_SCRIPT_RE: dict[str, re.Pattern[str]] = {
    "latin": re.compile(r"[A-Za-z\u00C0-\u024F\u1E00-\u1EFF]"),
    "hebrew": re.compile(r"[\u0590-\u05FF\uFB1D-\uFB4F]"),
    "arabic": re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]"),
    "cyrillic": re.compile(r"[\u0400-\u04FF\u0500-\u052F]"),
    "greek": re.compile(r"[\u0370-\u03FF\u1F00-\u1FFF]"),
    "han": re.compile(r"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]"),
    "kana": re.compile(r"[\u3040-\u30FF\u3400-\u4DBF\u4E00-\u9FFF]"),
    "hangul": re.compile(r"[\uAC00-\uD7AF\u1100-\u11FF\u3130-\u318F]"),
    "thai": re.compile(r"[\u0E00-\u0E7F]"),
    "devanagari": re.compile(r"[\u0900-\u097F]"),
    "armenian": re.compile(r"[\u0530-\u058F]"),
    "georgian": re.compile(r"[\u10A0-\u10FF]"),
    "bengali": re.compile(r"[\u0980-\u09FF]"),
    "tamil": re.compile(r"[\u0B80-\u0BFF]"),
    "telugu": re.compile(r"[\u0C00-\u0C7F]"),
    "malayalam": re.compile(r"[\u0D00-\u0D7F]"),
    "kannada": re.compile(r"[\u0C80-\u0CFF]"),
    "gujarati": re.compile(r"[\u0A80-\u0AFF]"),
    "gurmukhi": re.compile(r"[\u0A00-\u0A7F]"),
    "sinhala": re.compile(r"[\u0D80-\u0DFF]"),
    "khmer": re.compile(r"[\u1780-\u17FF]"),
    "lao": re.compile(r"[\u0E80-\u0EFF]"),
    "myanmar": re.compile(r"[\u1000-\u109F]"),
    "ethiopic": re.compile(r"[\u1200-\u137F]"),
}
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)


def letters(text: str) -> list[str]:
    return _LETTER.findall(text)


def script_ratio(text: str, script_name: str) -> float:
    """Share of letters in ``text`` that belong to ``script_name``."""
    found = letters(text)
    if not found:
        return 0.0
    pat = _SCRIPT_RE.get(script_name, _SCRIPT_RE["latin"])
    return sum(1 for ch in found if pat.match(ch)) / len(found)


def has_script(text: str, script_name: str) -> bool:
    pat = _SCRIPT_RE.get(script_name, _SCRIPT_RE["latin"])
    return bool(pat.search(text))


def script_of_char(ch: str) -> str:
    if ch.isascii():
        return "latin"
    for name_, pat in _SCRIPT_RE.items():
        if name_ in ("kana",):
            continue
        if pat.match(ch):
            return name_
    return "other"


def catalog() -> list[dict]:
    return [{"code": l.code, "name": l.name, "rtl": l.rtl} for l in sorted(LANGUAGES.values(), key=lambda x: x.name)]
