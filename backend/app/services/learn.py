"""Learn from edits: when the same word is corrected the same way again and again, suggest a Names and terms entry.

The pure part (``replacements``, ``source_candidates``, ``suggestions``) does no I/O. Nothing changes until the
person adds a suggestion; dismissed ones are not suggested again.
"""
from __future__ import annotations

import difflib
import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass, field

_BIDI = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069\u061c]")
_TAGS = re.compile(r"</?[a-z][^>]*>|\{[^}]*\}", re.I)
_WORD = re.compile(r"[^\W_]+(?:['’\"״׳-][^\W_]+)*", re.UNICODE)
MAX_WORDS = 3
COMMON = {
    "the", "a", "an", "and", "or", "but", "to", "of", "in", "on", "at", "for", "with", "is", "are", "was", "were", "be",
    "i", "you", "he", "she", "it", "we", "they", "me", "him", "her", "us", "them", "my", "your", "his", "our", "their",
    "this", "that", "what", "who", "not", "no", "yes", "do", "did", "have", "has", "had", "will", "can", "just", "so",
    "oh", "ok", "okay", "hey", "well", "all", "out", "up", "get", "got", "go", "know", "don't", "it's", "i'm", "you're",
}


def words(text: str) -> list[str]:
    return _WORD.findall(_TAGS.sub(" ", _BIDI.sub("", text or "")))


def replacements(before: str, after: str) -> list[tuple[str, str]]:
    """Short word changes from the AI's line to the person's: [('ג׳ון', 'ג׳ונתן')]."""
    a, b = words(before), words(after)
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if op == "replace" and i2 - i1 <= MAX_WORDS and j2 - j1 <= MAX_WORDS:
            out.append((" ".join(a[i1:i2]), " ".join(b[j1:j2])))
    return out


def source_candidates(sources: list[str]) -> list[str]:
    """Words every one of these source lines shares, names first: the likely original of the corrected word."""
    sets = [{w for w in words(s)} for s in sources]
    if not sets:
        return []
    shared = set.intersection(*sets)
    keep = [w for w in shared if w.lower() not in COMMON and not w.isdigit()]
    # names (capitalised) first, then longer words; keep the casing seen in the text
    return sorted(keep, key=lambda w: (not w[:1].isupper(), -len(w), w))[:5]


@dataclass
class Note:
    id: int
    target_lang: str
    show_id: int | None
    movie_id: int | None
    source: str
    before: str
    after: str


@dataclass
class Suggestion:
    key: str
    old: str
    new: str
    target_lang: str
    show_id: int | None
    movie_id: int | None
    candidates: list[str]
    note_ids: list[int] = field(default_factory=list)
    examples: list[dict] = field(default_factory=list)

    def view(self) -> dict:
        return {"key": self.key, "old": self.old, "new": self.new, "target_lang": self.target_lang, "show_id": self.show_id,
                "movie_id": self.movie_id, "candidates": self.candidates, "count": len(self.note_ids),
                "examples": self.examples[:3]}


def _key(lang: str, show: int | None, movie: int | None, old: str, new: str) -> str:
    return hashlib.sha1(f"{lang}|{show}|{movie}|{old}|{new}".encode()).hexdigest()[:16]


def suggestions(notes: list[Note], known_targets: set[str], min_count: int = 2) -> list[Suggestion]:
    """The same change seen at least ``min_count`` times, in one show, one movie, or anywhere."""
    groups: dict[tuple, list[Note]] = defaultdict(list)
    for n in notes:
        for old, new in set(replacements(n.before, n.after)):
            if new.lower() in known_targets:
                continue
            groups[(n.target_lang, old, new)].append(n)
    out = []
    for (lang, old, new), members in groups.items():
        if len(members) < min_count:
            continue
        shows = {m.show_id for m in members}
        movies = {m.movie_id for m in members}
        show = next(iter(shows)) if len(shows) == 1 and None not in shows else None
        movie = next(iter(movies)) if show is None and len(movies) == 1 and None not in movies else None
        out.append(Suggestion(
            _key(lang, show, movie, old, new), old, new, lang, show, movie, source_candidates([m.source for m in members]),
            [m.id for m in members], [{"source": m.source, "before": m.before, "after": m.after} for m in members],
        ))
    return sorted(out, key=lambda s: (-len(s.note_ids), s.new))
