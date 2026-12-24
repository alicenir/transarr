"""Exact timing from the subtitle inside the video.

That track was made with the video, so its times are right. When a separate file has the same words in the same
language, its lines are matched with the track word by word and take over its times, line by line. This also repairs
what one shift for the whole file can't: small differences, drift, and scenes that are missing or extra.
Pure logic, no I/O.
"""
from __future__ import annotations

import logging
import re
from bisect import bisect_left
from dataclasses import dataclass
from difflib import SequenceMatcher
from statistics import median

log = logging.getLogger(__name__)

Line = tuple[int, int, str]
MIN_WORDS = 30
SHARE = 0.6  # of the words must be the same, or it is another text and says nothing about the timing
NOTICE = 150  # ms; less than this can't be seen
CLEAR = 700  # one line this far off is reason enough
JUMP = 1000  # neighbours that differ more than this are on two sides of a cut
GONE = 3000  # a piece at least this long is missing from the video

_TAGS = re.compile(r"<[^>]*>|\{[^}]*\}")
_ASIDE = re.compile(r"\[[^\]]*\]|\([^)]*\)")
_SPEAKER = re.compile(r"^([-–\s]*)[A-Z][A-Z0-9 .'’&#-]*:(?=\s|$)", re.M)
_WORD = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]|[^\W_\u3040-\u30ff\u3400-\u9fff]+")


@dataclass
class Fit:
    """Where every line belongs. ``lines`` are (start, end) in the order given; one that ends before 0 is not shown."""

    state: str  # ok | off
    lines: list[tuple[int, int]]
    share: float = 1.0  # of the words found in the track
    changed: int = 0
    typical_ms: int = 0
    most_ms: int = 0
    gone: int = 0

    def view(self) -> dict:
        return {"state": self.state, "text": self.text(), "lines": self.lines, "offset_ms": self.typical_ms, "speed": 1.0}

    def text(self) -> str:
        if self.state == "ok":
            return "The lines come at the same moments as in the subtitle inside the video."
        parts = []
        if self.changed:
            parts.append(f"{self.changed} of {len(self.lines)} lines were off compared with the subtitle inside the video, "
                         f"usually by {_secs(self.typical_ms)} and by {_secs(self.most_ms)} at most.")
        if self.gone:
            parts.append(f"{self.gone} {'line belongs' if self.gone == 1 else 'lines belong'} to a scene that isn't in this video.")
        return " ".join(parts)


def _secs(ms: int) -> str:
    return f"{max(0.1, abs(ms) / 1000):.1f} seconds"


def words(text: str) -> list[tuple[str, float, float]]:
    """The spoken words, and where each starts and ends in the line (0 to 1)."""
    plain = _SPEAKER.sub(r"\1", _ASIDE.sub(" ", _TAGS.sub("", text)))
    found = [(m.group().casefold(), m.start(), m.end()) for m in _WORD.finditer(re.sub(r"['’`]", "", plain))]
    if not found:
        return []
    first, size = found[0][1], found[-1][2] - found[0][1]
    return [(w, (a - first) / size, (b - first) / size) for w, a, b in found]


def _pairs(a: list[str], b: list[str]) -> dict[int, int]:
    """Which word is which. Runs of three words are rare enough to find the place; what is left between them follows."""
    def grams(w: list[str]) -> list[tuple[str, ...]]:
        return [tuple(w[i:i + 3]) for i in range(len(w) - 2)]

    out: dict[int, int] = {}
    ai = bi = 0
    blocks = SequenceMatcher(None, grams(a), grams(b), autojunk=False).get_matching_blocks()
    for m in [*blocks[:-1], None]:
        i, j, n = (m.a, m.b, m.size + 2) if m else (len(a), len(b), 0)
        skip = max(0, ai - i, bi - j)
        i, j, n = i + skip, j + skip, n - skip
        if m and n <= 0:
            continue
        la, lb = i - ai, j - bi
        if 0 < la * lb <= 40_000:
            small = max(la, lb) <= 12
            for g in SequenceMatcher(None, a[ai:i], b[bi:j], autojunk=False).get_matching_blocks():
                if g.size >= 2 or small:  # one common word in a long gap is chance
                    out.update((ai + g.a + k, bi + g.b + k) for k in range(g.size))
        out.update((i + k, j + k) for k in range(n))
        ai, bi = i + n, j + n
    return out


def align(ours: list[Line], track: list[Line]) -> Fit | None:
    """The right time of each of our lines, or None when the track has another text."""
    shown = [i for i, (_, e, _) in enumerate(ours) if e > 0]
    asked, ours = ours, [(s, e if e > s or e <= 0 else s + 1000, text) for s, e, text in ours]  # some files have broken times
    track = sorted((x for x in track if x[1] > x[0]), key=lambda x: (x[0], x[1]))
    a: list[str] = []
    span: dict[int, tuple[int, int]] = {}  # line -> its words in a
    a_pos: list[float] = []
    for i in shown:
        w = words(ours[i][2])
        span[i] = (len(a), len(a) + len(w))
        a += [x[0] for x in w]
        a_pos += [x[1] for x in w]
    b: list[str] = []
    where: list[tuple[int, int, int, float]] = []  # word of the track -> cue, place from the front and from the back, position
    for c, (_, _, text) in enumerate(track):
        w = words(text)
        b += [x[0] for x in w]
        where += [(c, n, len(w) - 1 - n, x[1]) for n, x in enumerate(w)]
    if min(len(a), len(b)) < MIN_WORDS:
        return None
    pair = _pairs(a, b)
    share = len(pair) / min(len(a), len(b))
    if share < SHARE or len(b) < len(a) * 0.5:
        return None

    start: dict[int, int] = {}  # known exactly
    end: dict[int, int] = {}
    guess: dict[int, float] = {}  # from the place of its words inside a longer cue
    hits: dict[int, int] = {}
    for i in shown:
        lo, hi = span[i]
        found = [k for k in range(lo, hi) if k in pair]
        if not found:
            continue
        s, e, _ = ours[i]
        begins = {}  # when the line would start, going by each of its words
        for k in found:
            c, _, _, at = where[pair[k]]
            begins[k] = track[c][0] + (track[c][1] - track[c][0]) * at - (e - s) * a_pos[k]
        middle = median(begins.values())
        found = [k for k in found if abs(begins[k] - middle) <= 1500]  # a loose "my" of the line before isn't ours
        if not found:
            continue
        hits[i] = len(found)
        c, front, _, _ = where[pair[found[0]]]
        ts = track[c][0]
        guess[i] = begins[found[0]]
        if len(found) * 2 < hi - lo:
            continue
        if front == found[0] - lo:
            start[i] = ts
        c, _, back, _ = where[pair[found[-1]]]
        if back == hi - 1 - found[-1]:
            end[i] = track[c][1]
    known = sorted(start)
    moves = {i: start[i] - ours[i][0] for i in known}
    for n, i in enumerate(known):  # a short line matched with the same words somewhere else
        sides = [side for side in (known[max(0, n - 3): n], known[n + 1: n + 4]) if side]
        limit = 700 if hits[i] < 3 else 1500 if hits[i] < 5 else None
        if limit and sides and all(abs(moves[i] - median(moves[j] for j in side)) > limit for side in sides):
            start.pop(i)
            end.pop(i, None)
            guess.pop(i, None)
    known = sorted(start)
    if len(known) < 3:
        return None

    new: dict[int, int] = dict(start)
    gone: set[int] = set()
    for i in shown:
        if i in start:
            continue
        s = ours[i][0]
        n = bisect_left(known, i)
        p, q = known[n - 1] if n else None, known[n] if n < len(known) else None
        if p is None or q is None:
            j = q if p is None else p
            new[i] = s + start[j] - ours[j][0]
            continue
        mp, mq = start[p] - ours[p][0], start[q] - ours[q][0]
        if abs(mp - mq) <= JUMP:
            part = (s - ours[p][0]) / max(1, ours[q][0] - ours[p][0])
            new[i] = round(s + mp + (mq - mp) * min(1.0, max(0.0, part)))
        elif i in guess:
            best = min((s + mp, s + mq), key=lambda t: abs(t - guess[i]))
            new[i] = best if abs(best - guess[i]) <= JUMP else round(guess[i])
        elif mp - mq >= GONE and any(x.isalpha() for x in ours[i][2]):
            room = start[q] - end.get(p, start[p])
            need = sum(ours[k][1] - ours[k][0] for k in range(p + 1, q) if k in span)
            if room < need * 0.5:
                gone.add(i)
            new[i] = s + (mp if s - ours[p][1] <= ours[q][0] - ours[i][1] else mq)
        else:
            new[i] = s + (mp if s - ours[p][1] <= ours[q][0] - ours[i][1] else mq)

    order = [i for i in shown if i not in gone]
    for i, j in zip(reversed(order[:-1]), reversed(order[1:])):  # a line we had to place never comes after the next one
        if i not in start and ours[i][0] <= ours[j][0] and new[i] > new[j] - min(300, ours[j][0] - ours[i][0]):
            new[i] = new[j] - min(300, ours[j][0] - ours[i][0]) if new[i] > new[j] else new[i]
    for i, j in zip(order, order[1:]):
        if j not in start and ours[i][0] <= ours[j][0] and new[j] < new[i]:
            new[j] = new[i] + min(300, ours[j][0] - ours[i][0])
    out = [(s, e) for s, e, _ in asked]
    for n, i in enumerate(order):
        s, e, _ = ours[i]
        length = e - s
        stop = end.get(i, new[i] + length)
        if stop - new[i] < length * 0.7:  # as much time to read as it had
            stop = new[i] + length
        if n + 1 < len(order) and e <= ours[order[n + 1]][0] + 500:  # really meant to be on screen together otherwise
            after = new[order[n + 1]]
            if after > new[i]:
                stop = min(stop, after)
        out[i] = (new[i], max(stop, new[i] + min(length, 100)))
    for i in gone:
        out[i] = (-1 - (ours[i][1] - ours[i][0]), -1)

    off = [abs(new[i] - ours[i][0]) for i in order]
    late = [abs(out[i][1] - ours[i][1]) for i in order]
    changed = [max(x, y if y > CLEAR else 0) for x, y in zip(off, late) if x > NOTICE or y > CLEAR]
    wrong = bool(gone) or len(changed) >= max(3, len(order) * 0.02) or max(off, default=0) > CLEAR
    return Fit("off" if wrong else "ok", out, round(share, 3), len(changed), round(median(changed)) if changed else 0,
               max(changed, default=0), len(gone))


def borrow(lines: list[Line], source: list[Line]) -> list[Line] | None:
    """A translation has other words than the track. Its lines have the times of the subtitle it was made from, so they can
    take over that text. None when they don't belong together."""
    at = sorted((s, text) for s, _, text in source)
    starts = [s for s, _ in at]
    out, hit = [], 0
    for s, e, _ in lines:
        n = bisect_left(starts, s - 40)
        text = ""
        if n < len(at) and starts[n] <= s + 40:
            text, hit = at[n][1], hit + 1
        out.append((s, e, text))
    return out if lines and hit >= len(lines) * 0.8 else None


def as_map(lines: list[Line], fit: Fit) -> dict[str, tuple[int, int]]:
    """The same as ``Fit.lines``, by the old times: for files, where a line has no number of its own."""
    return {f"{s}-{e}": new for (s, e, _), new in zip(lines, fit.lines)}
