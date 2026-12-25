"""The Hebrew screen: a test clip for TVs and players, and which direction marks suit all of them.

The clip shows one tricky line written with the strongest marks. What people see there tells how their
player treats right-to-left text:

* ``perfect``: the marks work.
* ``jumped``: the player ignores the marks, the punctuation sits on the wrong side.
* ``boxes``: the text is in order but the marks show up as boxes.
* ``boxes_jumped``: both.
"""
from __future__ import annotations

import asyncio
import logging
import shutil
from collections import Counter
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Movie
from .rtl_formatter import OutCue, mark_line, smart_wrap, write_srt

log = logging.getLogger(__name__)

RESULTS = ("perfect", "jumped", "boxes", "boxes_jumped")
CLIP_NAME = "TransArr Hebrew test"
OLD_CLIP_NAME = "TransAI Hebrew test"  # 3.5.0 to 3.10.4
CLIP_LINE = "הרכבת ל-New York יוצאת ב-7:45!"
CLIP_SECONDS = 60
LAYOUT_LINE = "תגידי לאבא שאנחנו בדרך, ושלא יחתום על כלום עד שנגיע לשם מחר"
MIN_CHARS, MAX_CHARS = 28, 50

TRICKY = [
    ("Exclamation mark", ["לא ייאמן, סוף סוף הגעת!"]),
    ("Two speakers", ["- תביאי לי את המפתחות.", "- למה אני?"]),
    ("English name", ["הוא עובד ב-NASA משנת 1998."]),
    ("Time and place", ["טיסה 747 ל-New York ב-7:45."]),
    ("Money and brackets", ['זה עולה $1,250 (כולל מע"מ)...']),
    ("Temperature", ["בחוץ -5°C, אתה רציני?"]),
    ("Symbols", ["הוא כותב ב-C++ וב-C#."]),
    ("Quotes", ['"קוראים לי Tony," הוא אמר.']),
]


# ============================================================================ pure
def advise(players: list[tuple[str, str]]) -> dict | None:
    """The marks to write for these (name, result) pairs, and which players still need attention."""
    if not players:
        return None
    by = {r: [n for n, x in players if x == r] for r in RESULTS}
    ignoring = by["jumped"] + by["boxes_jumped"]
    reading = by["perfect"] + by["boxes"]
    if ignoring and reading:  # reordering the text for one would break the other
        return {"mode": "plain" if by["boxes"] and not by["perfect"] else "strong", "problem": "conflict", "names": ignoring}
    if ignoring:
        return {"mode": "flipped", "problem": None, "names": []}
    if by["boxes"]:
        return {"mode": "plain", "problem": "recheck" if by["perfect"] else None, "names": by["perfect"]}
    return {"mode": "strong", "problem": None, "names": []}


def tricky_lines(mode: str) -> list[dict]:
    """Each tricky line as an ordinary file has it, and as we write it."""
    return [{"name": n, "plain": lines, "ours": [mark_line(ln, mode) for ln in lines]} for n, lines in TRICKY]


def wraps(max_lines: int) -> dict[int, list[str]]:
    return {n: smart_wrap(LAYOUT_LINE, n, max_lines).split("\n") for n in range(MIN_CHARS, MAX_CHARS + 1)}


def clip_subtitle() -> str:
    line = mark_line(CLIP_LINE, "strong")
    return write_srt(OutCue(s * 1000 + 500, s * 1000 + 19_500, line) for s in range(0, CLIP_SECONDS, 20))


# ============================================================================ the clip in the library
async def clip_folder(session: AsyncSession) -> Path:
    """Next to the movies, so players that scan the movie library find it."""
    paths = (await session.execute(select(Movie.file_path).where(Movie.file_path.is_not(None)))).scalars()
    media = get_settings().media_dir
    roots = Counter(p.parent.parent for p in map(Path, paths) if media in p.parent.parent.parents)
    root = roots.most_common(1)[0][0] if roots else next((media / n for n in ("movies", "Movies") if (media / n).is_dir()), media)
    return root / CLIP_NAME


def clip_files(folder: Path) -> tuple[Path, Path]:
    return folder / f"{folder.name}.mp4", folder / f"{folder.name}.he.srt"


async def make_video(out: Path) -> None:
    """A quiet dark clip that every player can decode."""
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is missing")
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c=0x26305c:s=1280x720:r=24:d={CLIP_SECONDS}",
        "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={CLIP_SECONDS}", "-c:v", "libx264", "-preset", "veryfast",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", "-shortest", str(out),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    _, err = await proc.communicate()
    if proc.returncode:
        raise RuntimeError(err.decode(errors="replace")[:300])


async def create_clip(folder: Path) -> None:
    video, sub = clip_files(folder)
    cached = get_settings().config_dir / "hebrew-test.mp4"
    if not cached.exists():
        part = cached.with_name("hebrew-test.part.mp4")
        await make_video(part)
        part.replace(cached)

    def put() -> None:
        folder.mkdir(exist_ok=True)
        shutil.copyfile(cached, video)
        sub.write_bytes(clip_subtitle().encode("utf-8"))
        _remove(folder.with_name(OLD_CLIP_NAME))

    await asyncio.to_thread(put)


def remove_clip(folder: Path) -> None:
    """The clip, also one made while the app was called TransAI."""
    for d in (folder, folder.with_name(OLD_CLIP_NAME)):
        _remove(d)


def _remove(folder: Path) -> None:
    """Only our two files; the folder goes when nothing else is in it."""
    for f in clip_files(folder):
        f.unlink(missing_ok=True)
    if folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
