"""ffprobe wrapper with a per-file (mtime, size) TTL cache, plus embedded text-sub extraction."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..config import get_settings
from ..services.parser import normalize_lang

log = logging.getLogger(__name__)

TEXT_SUB_CODECS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}
EMBEDDED_SEP = "::stream="


@dataclass
class SubStream:
    index: int
    codec: str
    lang: str | None
    forced: bool = False
    sdh: bool = False
    title: str | None = None

    @property
    def text_based(self) -> bool:
        return self.codec in TEXT_SUB_CODECS


@dataclass
class ProbeResult:
    audio_langs: list[str] = field(default_factory=list)
    subtitles: list[SubStream] = field(default_factory=list)
    error: str | None = None



def parse_ffprobe_json(data: dict) -> ProbeResult:
    res = ProbeResult()
    for st in data.get("streams", []):
        tags = {k.lower(): v for k, v in (st.get("tags") or {}).items()}
        disp = st.get("disposition") or {}
        lang = normalize_lang(tags.get("language"))
        if st.get("codec_type") == "audio":
            if lang and lang not in res.audio_langs:
                res.audio_langs.append(lang)
        elif st.get("codec_type") == "subtitle":
            title = tags.get("title")
            tl = (title or "").lower()
            if lang is None and title:
                # untagged stream: "English SDH", "Hebrew (Forced)"...
                for word in re.split(r"[\s\(\)\[\]\-_,./]+", title):
                    lang = normalize_lang(word) if len(word) > 2 else None
                    if lang:
                        break
            res.subtitles.append(
                SubStream(
                    index=int(st.get("index", 0)),
                    codec=str(st.get("codec_name", "")).lower(),
                    lang=lang,
                    forced=bool(disp.get("forced")) or "forced" in tl,
                    sdh=bool(disp.get("hearing_impaired")) or "sdh" in tl or " cc" in f" {tl}",
                    title=title,
                )
            )
    return res


class ProbeCache:
    def __init__(self, ttl_seconds: int | None = None):
        self.ttl = ttl_seconds if ttl_seconds is not None else get_settings().probe_ttl_seconds
        self._cache: dict[str, tuple[float, int, float, ProbeResult]] = {}

    def get(self, path: Path) -> ProbeResult | None:
        try:
            st = path.stat()
        except OSError:
            return None
        hit = self._cache.get(str(path))
        if hit and hit[0] == st.st_mtime and hit[1] == st.st_size and time.monotonic() - hit[2] < self.ttl:
            return hit[3]
        return None

    def put(self, path: Path, result: ProbeResult) -> None:
        try:
            st = path.stat()
        except OSError:
            return
        self._cache[str(path)] = (st.st_mtime, st.st_size, time.monotonic(), result)


_cache = ProbeCache()


def ffprobe_available() -> bool:
    return shutil.which("ffprobe") is not None


async def probe(path: str | Path, cache: ProbeCache | None = None) -> ProbeResult:
    p = Path(path)
    cache = cache or _cache
    hit = cache.get(p)
    if hit is not None:
        return hit
    if not p.exists():
        return ProbeResult(error="file_missing")
    if not ffprobe_available():
        return ProbeResult(error="ffprobe_not_found")
    proc = await asyncio.create_subprocess_exec(
        "ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(p),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=60)
    except asyncio.TimeoutError:
        proc.kill()
        return ProbeResult(error="ffprobe_timeout")
    if proc.returncode != 0:
        return ProbeResult(error=f"ffprobe_failed: {err.decode(errors='replace')[:200]}")
    result = parse_ffprobe_json(json.loads(out.decode() or "{}"))
    cache.put(p, result)
    return result


def split_embedded_ref(ref: str) -> tuple[str, int | None]:
    if ref.endswith("::sound"):  # the video's sound, made into subtitles (services/listen.py)
        return ref[: -len("::sound")], None
    if EMBEDDED_SEP in ref:
        video, idx = ref.rsplit(EMBEDDED_SEP, 1)
        return video, int(idx)
    return ref, None


async def extract_subtitle(video: str | Path, stream_index: int, out_path: str | Path) -> Path:
    """Extract one embedded text subtitle stream to SRT. ffmpeg has to read the whole video for it."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y", "-v", "error", "-i", str(video), "-map", f"0:{stream_index}", "-f", "srt", str(out),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, err = await asyncio.wait_for(proc.communicate(), timeout=3600)
    except BaseException:  # stopped by the user, shut down or timed out: don't keep reading the NAS
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        raise
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg extraction failed: {err.decode(errors='replace')[:300]}")
    return out
