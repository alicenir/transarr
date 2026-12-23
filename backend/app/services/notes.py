"""Release notes, from CHANGELOG.md: this version's from the file that came with it, a newer one's from GitHub."""
from __future__ import annotations

import logging
import re
from pathlib import Path

import httpx

from .. import __version__
from .updates import newer

log = logging.getLogger(__name__)
URL = "https://raw.githubusercontent.com/alicenir/transarr/main/CHANGELOG.md"
_HEAD = re.compile(r"^## (\d+\.\d+\.\d+)(?: \((\d{4}-\d{2}-\d{2})\))?\s*$")
_LEAD = re.compile(r"^\*\*(.+?)\*\*\s*(.*)$", re.S)


def parse(text: str) -> list[dict]:
    """[{version, date, items: [{lead, text}]}] in the order of the file. Pure."""
    out: list[dict] = []
    points: list[str] = []
    for line in text.splitlines():
        if m := _HEAD.match(line):
            points = []
            out.append({"version": m[1], "date": m[2], "items": points})
        elif line.startswith("- "):
            points.append(line[2:].strip().replace("`", ""))
        elif line.startswith("  ") and line.strip() and points:
            points[-1] += " " + line.strip().replace("`", "")
    for v in out:
        v["items"] = [{"lead": m[1], "text": m[2]} if (m := _LEAD.match(p)) else {"lead": "", "text": p} for p in v["items"]]
    return out


def ours() -> list[dict]:
    """The notes that came with this install."""
    here = Path(__file__).resolve()
    for folder in here.parents[2:4]:  # beside the app in the image, one higher in the repository
        if (folder / "CHANGELOG.md").is_file():
            return [v for v in parse((folder / "CHANGELOG.md").read_text(encoding="utf-8")) if not newer(v["version"], __version__)]
    return []


_fetched: dict[str, list[dict]] = {}


async def coming(version: str, http: httpx.AsyncClient | None = None) -> list[dict]:
    """What the versions after this one bring. Nice to have, so no answer is an empty list."""
    if version not in _fetched:
        try:
            if http is not None:
                r = await http.get(URL)
            else:
                async with httpx.AsyncClient(timeout=15) as client:
                    r = await client.get(URL)
            r.raise_for_status()
        except httpx.HTTPError as e:
            log.info("release notes not read: %s", type(e).__name__)
            return []
        found = [v for v in parse(r.text) if newer(v["version"], __version__)]
        if not found:
            return []
        _fetched[version] = found
    return _fetched[version]
