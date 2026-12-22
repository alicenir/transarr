"""Subtitles from the sound: when a title has no subtitle at all, listen to its audio and write down what is said.

The audio goes to OpenAI's speech-to-text (``whisper-1``) or to any address that answers the same way, such as a
Whisper server on the NAS. It is cut into ten-minute parts so each stays far under the 25 MB limit. What comes back
becomes the source lines of an ordinary translation. A finished transcript is kept in /config/transcripts, so a
second target language or a restart never pays for it twice.
"""
from __future__ import annotations

import asyncio
import csv
import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..config import decrypt_secret, get_settings, redact
from ..models import Service
from ..settings_store import SettingsStore
from . import parser as P

log = logging.getLogger(__name__)

SOUND = "::sound"
PART_SECONDS = 600
MAX_CUE_MS = 6500
MAX_CUE_CHARS = 84


def sound_ref(video: str) -> str:
    return f"{video}{SOUND}"


def is_sound(ref: str | None) -> bool:
    return bool(ref) and ref.endswith(SOUND)


@dataclass
class SoundSource:
    """Stands in for a subtitle when there is none: the video's own sound."""

    path: str
    lang: str | None = None
    caption: str = "none"
    kind: str = "sound"
    fmt: str | None = None
    created_by_us: bool = False


class ListenError(RuntimeError):
    """Written for people."""


# ---------------------------------------------------------------------------- pure
def _pieces(text: str, n: int) -> list[str]:
    words = text.split()
    if n <= 1 or len(words) < 2:
        return [text]
    n = min(n, len(words))
    size = len(words) / n
    return [" ".join(words[round(i * size):round((i + 1) * size)]) for i in range(n)]


def segments_to_cues(segments: list[dict], offset_ms: int = 0) -> list[tuple[int, int, str]]:
    """Speech segments (seconds) to cues (ms). A long segment is cut at word boundaries, its time shared by length."""
    out: list[tuple[int, int, str]] = []
    for seg in segments:
        text = re.sub(r"\s+", " ", str(seg.get("text") or "")).strip()
        if not text or seg.get("start") is None or seg.get("end") is None:
            continue
        start = offset_ms + round(float(seg["start"]) * 1000)
        end = offset_ms + round(float(seg["end"]) * 1000)
        if end <= start:
            end = start + 1000
        n = max(-(-(end - start) // MAX_CUE_MS), -(-len(text) // MAX_CUE_CHARS), 1)
        parts = [p for p in _pieces(text, n) if p]
        total = sum(len(p) for p in parts) or 1
        t = start
        for i, p in enumerate(parts):
            stop = end if i == len(parts) - 1 else t + round((end - start) * len(p) / total)
            out.append((t, stop, _wrap(p)))
            t = stop
    out.sort(key=lambda c: c[0])
    for i in range(len(out) - 1):  # no overlaps between parts
        s, e, txt = out[i]
        if e > out[i + 1][0]:
            out[i] = (s, max(s + 1, out[i + 1][0]), txt)
    return out


def _wrap(text: str, width: int = 42) -> str:
    if len(text) <= width:
        return text
    words, best = text.split(), None
    for i in range(1, len(words)):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        score = max(len(a), len(b))
        if best is None or score < best[0]:
            best = (score, f"{a}\n{b}")
    return best[1] if best else text


def to_srt(cues: list[tuple[int, int, str]]) -> str:
    def ts(ms: int) -> str:
        h, ms = divmod(ms, 3_600_000)
        m, ms = divmod(ms, 60_000)
        s, ms = divmod(ms, 1000)
        return f"{h:02}:{m:02}:{s:02},{ms:03}"
    return "\n".join(f"{i}\n{ts(s)} --> {ts(e)}\n{t}\n" for i, (s, e, t) in enumerate(cues, start=1))


# ---------------------------------------------------------------------------- the service
@dataclass
class Spoken:
    path: Path  # an SRT of what is said
    minutes: float
    cost_usd: float
    reused: bool


class Listener:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore, http: httpx.AsyncClient):
        self.sessionmaker, self.store, self.http = sessionmaker, store, http

    @property
    def folder(self) -> Path:
        return get_settings().config_dir / "transcripts"

    async def where(self, session: AsyncSession) -> tuple[str, str | None] | None:
        """(address, key): the address in the settings, or else the first OpenAI service."""
        if self.store["listen_url"]:
            return self.store["listen_url"].rstrip("/"), self.store["listen_api_key"] or None
        svc = (await session.execute(
            select(Service).where(Service.provider == "openai", Service.enabled.is_(True)).order_by(Service.position)
        )).scalars().first()
        if svc is None or not svc.api_key_enc:
            return None
        return (svc.base_url or "https://api.openai.com/v1").rstrip("/"), decrypt_secret(svc.api_key_enc)

    async def available(self) -> bool:
        if self.store["listen_mode"] == "off":
            return False
        async with self.sessionmaker() as session:
            return await self.where(session) is not None

    def _kept(self, video: Path) -> Path:
        st = video.stat()
        key = hashlib.sha256(f"{video}|{st.st_size}|{st.st_mtime_ns}|{self.store['listen_model']}".encode()).hexdigest()[:24]
        return self.folder / f"{key}.srt"

    async def split(self, video: Path, workdir: Path) -> list[tuple[Path, float]]:
        """Mono 16 kHz speech-quality parts: (file, start in seconds). ffmpeg reads the whole video once."""
        listing = workdir / "parts.csv"
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-v", "error", "-i", str(video), "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000",
            "-b:a", "32k", "-f", "segment", "-segment_time", str(PART_SECONDS), "-segment_list", str(listing),
            "-segment_list_type", "csv", str(workdir / "part%03d.mp3"),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, err = await asyncio.wait_for(proc.communicate(), timeout=3 * 3600)
        except BaseException:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            raise
        if proc.returncode != 0:
            raise ListenError(f"The sound could not be read from the video: {err.decode(errors='replace')[:200]}")
        with listing.open(newline="") as fh:
            return [(workdir / row[0], float(row[1])) for row in csv.reader(fh) if row]

    async def _part(self, url: str, key: str | None, part: Path, lang: str | None) -> dict:
        data = {"model": self.store["listen_model"], "response_format": "verbose_json", "timestamp_granularities[]": "segment"}
        if lang:
            data["language"] = lang.split("-")[0]
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        last = ""
        for attempt in range(3):
            try:
                resp = await self.http.post(f"{url}/audio/transcriptions", headers=headers, data=data,
                                            files={"file": (part.name, part.read_bytes(), "audio/mpeg")}, timeout=600)
            except httpx.TransportError as e:
                last = type(e).__name__
                await asyncio.sleep(2 * (attempt + 1))
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                last = f"HTTP {resp.status_code}"
                await asyncio.sleep(2 * (attempt + 1))
                continue
            if resp.status_code in (401, 403):
                raise ListenError("The speech-to-text service refused the key. Check it in Settings.")
            if resp.status_code >= 400:
                raise ListenError(f"The speech-to-text service said no: {redact(resp.text[:200])}")
            return resp.json()
        raise ListenError(f"The speech-to-text service did not answer ({last}). It will be tried again later.")

    async def transcribe(self, video: str, workdir: Path, lang: str | None = None) -> Spoken:
        path = Path(video)
        if not path.exists():
            raise FileNotFoundError(f"video not found: {video}")
        kept = await asyncio.to_thread(self._kept, path)
        if kept.exists():
            return Spoken(kept, 0.0, 0.0, True)
        async with self.sessionmaker() as session:
            where = await self.where(session)
        if where is None:
            raise ListenError("Making subtitles from the sound needs an OpenAI service, or a speech-to-text address "
                              "in Settings, AI services.")
        url, key = where
        cues: list[tuple[int, int, str]] = []
        seconds = 0.0
        for part, start in await self.split(path, workdir):
            answer = await self._part(url, key, part, lang)
            cues += segments_to_cues(answer.get("segments") or [], round(start * 1000))
            seconds += float(answer.get("duration") or 0) or PART_SECONDS
        if not cues:
            raise ListenError("Nothing was said in the video, or the speech could not be made out.")
        minutes = seconds / 60
        cost = round(minutes * float(self.store["listen_price"]), 6)
        kept.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(kept.write_text, to_srt(cues), "utf-8")
        log.info("listened to %s: %d lines from %.1f minutes", path.name, len(cues), minutes)
        return Spoken(kept, minutes, cost, False)

    @staticmethod
    def parse(spoken: Spoken) -> P.ParsedSubtitle:
        return P.parse_subtitle_file(spoken.path)
