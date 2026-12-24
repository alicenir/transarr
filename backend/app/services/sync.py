"""Does the subtitle match the sound? Compares when people speak with when lines are on screen.

Only short samples are read, spread over the video, so it takes seconds even on a NAS and no AI is used.
The sound becomes a loudness curve of the voice range; the lines become an on/off curve. The timing where
the two agree best is the right one. Subtitles made for another release are off by a constant amount, run
at another speed (25 instead of 23.976 pictures a second), or differ from some scene on.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
from array import array
from dataclasses import asdict, dataclass
from itertools import accumulate
from operator import itemgetter
from pathlib import Path

log = logging.getLogger(__name__)

FRAME = 50  # ms, the resolution of both curves
RATE = 8000  # Hz
WINDOW = 20_000  # ms of sound per sample
SAMPLES = 12
REACH = 60_000  # the largest shift looked for, ms
SHIFTS = range(-(REACH // FRAME), REACH // FRAME + 1)
MIN_LINES = 20
SURE, WEAK = 6.5, 0.25  # how far the best timing must stand out, and agree, before it is believed
PART_SURE, PART_SCORE = 3.5, 0.28  # the same for a part of the video
CLOSE = 1000  # ms; the check itself is about half a second exact, so less than this is not called wrong
SPEEDS = (1.0, 24 / 23.976, 23.976 / 24, 25 / 23.976, 23.976 / 25, 25 / 24, 24 / 25)
_NOT_SPOKEN = re.compile(r"\[[^\]]*\]|\([^)]*\)|<[^>]*>|♪[^♪]*♪?")


@dataclass
class Timing:
    """What the check found. A line belongs at ``ms * speed + offset_ms``."""

    state: str  # ok | off | cut | unknown
    offset_ms: int = 0
    speed: float = 1.0
    score: float = 0.0
    start_ms: int = 0  # how much the first and the last lines are off
    end_ms: int = 0

    def view(self) -> dict:
        return {**asdict(self), "text": self.text()}

    def text(self) -> str:
        """What a person needs to know."""
        if self.state == "ok":
            return "The lines fit the sound."
        if self.state == "cut":
            return "Part of the subtitle doesn't fit this video. It was probably made for a longer or shorter version."
        if self.state == "unknown":
            return "The sound didn't give a clear answer. There may be too little speech, or the subtitle belongs to another video."
        if abs(self.start_ms - self.end_ms) < 1000:
            return f"The lines come about {_long(self.offset_ms)} too {'early' if self.offset_ms > 0 else 'late'}."
        return f"The lines drift away from the sound: {_long(self.start_ms)} off at the start, {_long(self.end_ms)} at the end."


def _long(ms: int) -> str:
    s = abs(ms) / 1000
    return f"{s:.1f} seconds" if s < 60 else f"{int(s // 60)} min {int(s % 60)} s"


def moved(ms: int, move: dict, back: bool = False) -> int:
    """Where a line goes (or, ``back``, where it came from)."""
    return round((ms - move["offset_ms"]) / move["speed"]) if back else round(ms * move["speed"] + move["offset_ms"])


_TIMES = re.compile(r"^(\s*)(\d+):(\d\d):(\d\d)[,.](\d{1,3})(\s*-->\s*)(\d+):(\d\d):(\d\d)[,.](\d{1,3})(.*)$")


def _stamp(ms: int) -> str:
    ms = max(0, ms)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def shift_srt(text: str, move: dict) -> str:
    """The same SubRip text with every time corrected. A subtitle that would end before the video starts is dropped.
    ``move`` is one shift and speed for all, or a ``map`` of old to new times (align.py)."""
    out: list[str] = []
    places = move.get("map")

    def place(start: int, end: int) -> tuple[int, int]:
        if places is None:
            return moved(start, move), moved(end, move)
        return places.get(f"{start}-{end}", (start, end))

    for block in re.split(r"\n[ \t]*\n+", text.replace("\r\n", "\n")):
        lines, drop = block.split("\n"), False
        for i, ln in enumerate(lines):
            m = _TIMES.match(ln)
            if not m:
                continue
            h1, m1, s1, f1, h2, m2, s2, f2 = (m.group(k) for k in (2, 3, 4, 5, 7, 8, 9, 10))
            start, end = place(*((int(h) * 60 + int(mi)) * 60000 + int(s) * 1000 + int(f.ljust(3, "0"))
                                 for h, mi, s, f in ((h1, m1, s1, f1), (h2, m2, s2, f2))))
            drop = end <= 0
            lines[i] = f"{m.group(1)}{_stamp(start)}{m.group(6)}{_stamp(end)}{m.group(11)}"
            break
        if not drop:
            out.append("\n".join(lines))
    return "\n\n".join(out)


def combine(first: dict | None, then: dict) -> dict:
    """Two corrections after each other as one."""
    a = first or {"speed": 1.0, "offset_ms": 0}
    return {"speed": a["speed"] * then["speed"], "offset_ms": round(a["offset_ms"] * then["speed"] + then["offset_ms"])}


Span = tuple[int, int]
Line = tuple[int, int, str]
Sample = tuple[int, list[float]]  # where it starts in the video (ms), and its loudness curve


def spoken(lines: list[tuple[int, int, str]]) -> list[Span]:
    """When something is said, without sound descriptions and songs."""
    return sorted((s, e) for s, e, text in lines if e > s and any(c.isalpha() for c in _NOT_SPOKEN.sub("", text)))


def pick_windows(spans: list[Span], count: int = SAMPLES, length: int = WINDOW) -> list[int]:
    """Moments to listen to: spread over the video, each where talk and silence alternate most."""
    if not spans:
        return []
    first, last = spans[0][0], spans[-1][1]
    step = (last - first) / count
    if step < length:
        count = max(1, int((last - first) // length))
        step = (last - first) / count
    out = []
    for i in range(count):
        lo, hi = first + i * step, max(first + i * step, first + (i + 1) * step - length)
        starts = [int(lo + (hi - lo) * k / 8) for k in range(9)] if hi > lo else [int(lo)]

        def worth(at: int) -> float:
            talk = sum(max(0, min(e, at + length) - max(s, at)) for s, e in spans)
            share = min(1.0, talk / length)
            return share * (1 - share)

        out.append(max(starts, key=worth))
    return out


def loudness(pcm: bytes) -> list[float]:
    """The curve of one sample: how loud each moment is compared with the rest of the sample."""
    data = array("h")
    data.frombytes(pcm[: len(pcm) // 2 * 2])
    size = RATE * FRAME // 1000
    level = [math.log10(1.0 + math.sumprod(c, c) / size) for i in range(0, len(data) - size + 1, size) for c in (data[i:i + size],)]
    if len(level) < 200:
        return []
    mean = sum(level) / len(level)
    spread = math.sqrt(sum((x - mean) ** 2 for x in level) / len(level))
    return [max(-2.0, min(2.0, (x - mean) / spread)) for x in level] if spread > 0.05 else []


def _curve(spans: list[Span], speed: float, frames: int) -> list[float]:
    """On/off curve of the lines, with ``REACH`` of room on both sides."""
    pad = REACH // FRAME
    on = [0.0] * (frames + 2 * pad)
    for s, e in spans:
        a, b = int(s * speed / FRAME) + pad, int(e * speed / FRAME) + pad
        for i in range(max(0, a), min(len(on), b)):
            on[i] = 1.0
    return on


def _match(samples: list[Sample], on: list[float]) -> list[list[tuple[float, float]]]:
    """For each sample and shift: how much sound falls on lines, and how many moments have a line."""
    total = list(accumulate(on, initial=0.0))
    out = []
    for at, curve in samples:
        row, n = [], len(curve)
        for d in SHIFTS:
            a = at // FRAME + REACH // FRAME - d
            row.append((math.sumprod(curve, on[a:a + n]), total[a + n] - total[a]) if a >= 0 and a + n <= len(on) else (0.0, 0.0))
        out.append(row)
    return out


@dataclass
class _Fit:
    score: float  # how well sound and lines agree, -1 to 1
    shift: int  # in frames
    clear: float  # how far it stands out from every other shift
    scores: list[float]


def _best(rows: list[list[tuple[float, float]]], n: int) -> _Fit:
    """The best shift for these samples together, ``n`` frames of sound."""
    scores = []
    for cells in zip(*rows):
        share = sum(lit for _, lit in cells) / n
        scores.append(sum(dot for dot, _ in cells) / (n * math.sqrt(share * (1 - share))) if 0.02 < share < 0.98 else 0.0)
    i, best = max(enumerate(scores), key=itemgetter(1))
    near = 2000 // FRAME
    rest = scores[: max(0, i - near)] + scores[i + near + 1:]
    mean = sum(rest) / len(rest)
    spread = math.sqrt(sum((x - mean) ** 2 for x in rest) / len(rest)) or 1.0
    return _Fit(best, SHIFTS[i], (best - mean) / spread, scores)


def analyse(samples: list[Sample], spans: list[Span]) -> Timing:
    """The timing of these lines against the sound."""
    samples = sorted((s for s in samples if s[1]), key=itemgetter(0))
    if len(samples) < 6 or len(spans) < MIN_LINES:
        return Timing("unknown")
    n = sum(len(c) for _, c in samples)
    frames = int(max(spans[-1][1], samples[-1][0] + WINDOW) * max(SPEEDS)) // FRAME + 1
    best = None
    for speed in SPEEDS:
        rows = _match(samples, _curve(spans, speed, frames))
        fit = _best(rows, n)
        if best is None or fit.score > best[0].score + 0.04:  # the normal speed unless another is clearly better
            best = fit, speed, rows
    fit, speed, rows = best
    if _cut(samples, rows):
        return Timing("cut", score=round(fit.score, 3))
    offset = fit.shift * FRAME
    start, end = (round(x * (speed - 1) + offset) for x in (spans[0][0], spans[-1][1]))
    state = "unknown" if fit.clear < SURE or fit.score < WEAK else "ok" if max(abs(start), abs(end)) < CLOSE else "off"
    return Timing(state, offset, speed, round(fit.score, 3), start, end)


def _cut(samples: list[Sample], rows: list[list[tuple[float, float]]]) -> bool:
    """Two parts of the video each fit clearly, but not at the same shift: a scene is missing or extra."""
    parts = [_best(rows[i:i + 4], sum(len(c) for _, c in samples[i:i + 4])) for i in range(len(rows) - 3)]
    parts = [p for p in parts if p.clear >= PART_SURE and p.score >= PART_SCORE]
    for a in parts:
        for b in parts:
            i = a.shift - SHIFTS[0]
            here = max(b.scores[max(0, i - 10): i + 11])  # how the other part does at this part's timing
            if abs(a.shift - b.shift) * FRAME > 1500 and b.score - here > 0.18:
                return True
    return False


# ---------------------------------------------------------------- listening
async def _run(*cmd: str, timeout: float) -> bytes:
    proc = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        proc.kill()
        await proc.wait()
        raise
    return out


async def listen(video: str, starts: list[int]) -> list[Sample]:
    """Loudness of the voices at these moments. Empty when the sound can't be read."""
    try:
        layout = (await _run("ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=channel_layout",
                             "-of", "csv=p=0", video, timeout=60)).decode(errors="replace").strip()
        if not layout:
            return []
        centre = "pan=mono|c0=FC," if layout.startswith(("5.1", "7.1")) else ""  # where films put the voices
        two_at_once = asyncio.Semaphore(2)

        async def sample(at: int) -> Sample:
            async with two_at_once:
                try:
                    pcm = await _run("ffmpeg", "-v", "error", "-ss", f"{at / 1000:.3f}", "-i", video, "-t", str(WINDOW // 1000),
                                     "-map", "0:a:0", "-vn", "-sn", "-dn", "-af", f"{centre}highpass=f=250,lowpass=f=3400",
                                     "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-", timeout=60)
                except asyncio.TimeoutError:
                    return at, []
            return at, await asyncio.to_thread(loudness, pcm)

        async with asyncio.TaskGroup() as group:  # stopping one stops all, and their ffmpeg
            tasks = [group.create_task(sample(at)) for at in starts]
        return [t.result() for t in tasks]
    except (OSError, asyncio.TimeoutError, ExceptionGroup) as e:
        log.info("could not listen to the video: %s", e)
        return []


async def check(video: str, lines: list[tuple[int, int, str]]) -> Timing:
    """Compare a subtitle, as (start, end, text) lines, with the sound of its video."""
    spans = spoken(lines)
    if len(spans) < MIN_LINES or not await asyncio.to_thread(Path(video).is_file):
        return Timing("unknown")
    samples = await listen(video, pick_windows(spans))
    result = await asyncio.to_thread(analyse, samples, spans)
    log.info("timing check: %s, %d ms, speed %.4f, score %.2f, %d samples", result.state, result.offset_ms, result.speed,
             result.score, len(samples))
    return result
