"""Plex and Jellyfin (or Emby): tell them a subtitle was written, so it shows up without waiting
for their next library scan. Only the folder of that title is looked at again."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import PurePosixPath

import httpx

from ..config import redact, register_secret
from .base import ArrClient, ArrError

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Library:
    id: str
    name: str
    kind: str  # "movies", "shows" or "" (mixed)
    locations: tuple[str, ...]


def _norm(p: str) -> str:
    return p.replace("\\", "/").rstrip("/") or "/"


def _under(path: str, root: str) -> bool:
    path, root = _norm(path), _norm(root)
    fold = len(root) > 1 and root[1] == ":"  # Windows paths ignore case
    if fold:
        path, root = path.lower(), root.lower()
    return path == root or path.startswith(root.rstrip("/") + "/")


def folders_to_scan(libraries: list[Library], kind: str, seen_as: list[str], tail: str) -> list[tuple[Library, str]]:
    """Where the media server keeps this title's folder.

    `seen_as` is the folder as TransArr and as Radarr/Sonarr see it; one of them is often what the
    media server sees too. Otherwise the server stores it under its own folder for the library, so
    the title's folder (`tail`: "Movie (2020)", or "Show/Season 01") is tried under each of those.
    """
    for lib in libraries:
        for loc in lib.locations:
            for path in seen_as:
                if path and _under(path, loc):
                    return [(lib, _norm(path))]
    fitting = [lib for lib in libraries if lib.kind in (kind, "")]
    return [(lib, f"{_norm(loc).rstrip('/')}/{tail}") for lib in fitting for loc in lib.locations]


def tail_of(folder: str, top: str | None, depth: int) -> str:
    """The title's own part of a folder: from the show folder down, or the last `depth` folders."""
    parts = PurePosixPath(_norm(folder)).parts
    if top:
        name = PurePosixPath(_norm(top)).name
        if name in parts:
            return "/".join(parts[len(parts) - 1 - parts[::-1].index(name):])
    return "/".join(parts[-depth:])


class PlexClient(ArrClient):
    api_prefix = ""
    key_header = "X-Plex-Token"
    name = "Plex"

    async def system_status(self) -> dict:
        data = await self.get("/")
        box = (data or {}).get("MediaContainer", {})
        return {"version": box.get("version"), "appName": "Plex", "name": box.get("friendlyName")}

    async def libraries(self) -> list[Library]:
        data = await self.get("/library/sections")
        kinds = {"movie": "movies", "show": "shows"}
        return [
            Library(str(d["key"]), d.get("title", ""), kinds.get(d.get("type"), "other"),
                    tuple(loc["path"] for loc in d.get("Location", []) if loc.get("path")))
            for d in (data or {}).get("MediaContainer", {}).get("Directory", [])
        ]

    async def scan(self, library: Library, folder: str) -> None:
        await self.request("GET", f"/library/sections/{library.id}/refresh", params={"path": folder})


class JellyfinClient(ArrClient):
    api_prefix = ""
    key_header = "X-Emby-Token"  # Emby, and older Jellyfin; newer Jellyfin reads Authorization
    name = "Jellyfin"

    def _headers(self) -> dict:
        return {"Authorization": f'MediaBrowser Token="{self.api_key}"'}

    async def system_status(self) -> dict:
        data = await self.get("/System/Info")
        return {"version": (data or {}).get("Version"), "appName": "Jellyfin", "name": (data or {}).get("ServerName")}

    async def libraries(self) -> list[Library]:
        data = await self.get("/Library/VirtualFolders")
        kinds = {"movies": "movies", "tvshows": "shows", None: "", "mixed": ""}
        return [
            Library(str(d.get("ItemId") or d.get("Name")), d.get("Name", ""), kinds.get(d.get("CollectionType"), "other"),
                    tuple(d.get("Locations") or ()))
            for d in data or []
        ]

    async def scan(self, library: Library, folder: str) -> None:
        await self.request("POST", "/Library/Media/Updated", json={"Updates": [{"Path": folder, "UpdateType": "Modified"}]})


async def tell(client: PlexClient | JellyfinClient, kind: str, seen_as: list[str], tail: str) -> int:
    """Ask the server to look at the title's folder again. Returns how many folders were sent."""
    register_secret(client.api_key)
    try:
        targets = folders_to_scan(await client.libraries(), kind, seen_as, tail)
        for lib, folder in targets:
            await client.scan(lib, folder)
        return len(targets)
    except (ArrError, httpx.HTTPError) as e:
        log.warning("%s rescan failed: %s", client.name, redact(str(e)))
        return 0
