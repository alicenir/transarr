"""Watch now, the pure part: which lines go first, and up to where the film can be watched already."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class LineLike(Protocol):
    start_ms: int
    end_ms: int
    status: str


def in_order(batches: list[list[LineLike]], at: int) -> list[list[LineLike]]:
    """From the minute that is on the screen to the end, then what came before it."""
    return sorted(batches, key=lambda b: (b[-1].end_ms <= at, b[0].start_ms))


def ready_until(lines: Sequence[LineLike], at: int) -> int:
    """The film can be watched from ``at`` up to here: the first line after it that isn't translated yet, or the end."""
    if not lines:
        return at
    waiting = [ln.start_ms for ln in lines if ln.status == "pending" and ln.end_ms > at]
    return max(at, min(waiting)) if waiting else max(at, max(ln.end_ms for ln in lines))


def worth_saving(until: int, had: int, step: int, end: int) -> bool:
    """Save again after every ``step`` of film, and when the end is reached."""
    return until > had and (until - had >= step or until >= end)


def clock(ms: int) -> str:
    s = max(0, ms) // 1000
    return f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02}" if s >= 3600 else f"{s // 60}:{s % 60:02}"
