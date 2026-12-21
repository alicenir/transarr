"""Still pictures from a video, shown behind the subtitle being checked. Kept in a small cache."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)

KEEP = 300
_two_at_once = asyncio.Semaphore(2)  # reading a big file from a NAS is slow enough as it is


def _cache_dir() -> Path:
    d = Path(tempfile.gettempdir()) / "transarr-frames"
    d.mkdir(exist_ok=True)
    return d


def _prune(folder: Path) -> None:
    files = sorted(folder.glob("*.jpg"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[KEEP:]:
        old.unlink(missing_ok=True)


async def frame(video: str, at_ms: int, width: int = 960) -> Path | None:
    """A JPEG of the video at this moment, or None when it can't be made."""
    src = Path(video)
    if not await asyncio.to_thread(src.is_file):
        return None
    folder = _cache_dir()
    out = folder / f"{hashlib.sha256(f'{src}|{at_ms}|{width}'.encode()).hexdigest()[:32]}.jpg"
    if out.exists():
        return out
    async with _two_at_once:
        part = out.with_name(out.stem + ".part.jpg")
        try:
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y", "-v", "error", "-ss", f"{max(0, at_ms) / 1000:.2f}", "-i", str(src), "-an", "-sn", "-frames:v", "1",
                "-vf", f"scale={width}:-2", "-q:v", "5", str(part),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                await asyncio.wait_for(proc.wait(), timeout=25)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                proc.kill()
                raise
        except (OSError, asyncio.TimeoutError):
            return None
        if proc.returncode or not part.exists() or not part.stat().st_size:
            part.unlink(missing_ok=True)
            return None
        part.replace(out)
        await asyncio.to_thread(_prune, folder)
    return out
