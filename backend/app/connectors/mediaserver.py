"""Plex, Jellyfin and Emby: tell them a subtitle was written, so it shows up without waiting
for their next library scan. Only the folder of that title is looked at again."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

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
    key_header = "X-Emby-Token"  # older Jellyfin; newer Jellyfin reads Authorization
    name = "Jellyfin"

    def _headers(self) -> dict:
        return {"Authorization": f'MediaBrowser Token="{self.api_key}"'}

    async def system_status(self) -> dict:
        data = await self.get("/System/Info")
        return {"version": (data or {}).get("Version"), "appName": "Jellyfin", "name": (data or {}).get("ServerName")}

    async def libraries(self) -> list[Library]:
        return self._libraries(await self.get("/Library/VirtualFolders"))

    @staticmethod
    def _libraries(folders: list[dict] | None) -> list[Library]:
        kinds = {"movies": "movies", "tvshows": "shows", None: "", "mixed": ""}
        return [
            Library(str(d.get("ItemId") or d.get("Name")), d.get("Name", ""), kinds.get(d.get("CollectionType"), "other"),
                    tuple(d.get("Locations") or ()))
            for d in folders or []
        ]

    async def scan(self, library: Library, folder: str) -> None:
        await self.request("POST", "/Library/Media/Updated", json={"Updates": [{"Path": folder, "UpdateType": "Modified"}]})

    async def users(self) -> list[dict]:
        return await self.get("/Users") or []

    async def say(self, session: str, text: str) -> None:
        """A line on the screen of the television."""
        await self.request("POST", f"/Sessions/{session}/Message", json={"Header": "TransArr", "Text": text, "TimeoutMs": 10_000})

    async def play(self, session: str, first: dict, tracks: dict) -> None:
        """Start a video. `first`: which one and from where; `tracks`: with which subtitle and sound."""
        await self.request("POST", f"/Sessions/{session}/Playing", params={**first, **tracks}, attempts=1)


class EmbyClient(JellyfinClient):
    """Jellyfin grew out of Emby and most of it still works the same. What differs is here."""

    api_prefix = "/emby"
    name = "Emby"

    def __init__(self, base_url: str, *args: Any, **kw: Any):
        super().__init__(re.sub(r"/emby/?$", "", base_url.strip(), flags=re.I), *args, **kw)

    def _headers(self) -> dict:
        return {}  # the key goes in X-Emby-Token

    async def system_status(self) -> dict:
        data = await self.get("/System/Info") or {}
        # Jellyfin may answer at Emby's addresses too, and then says who it is
        return {"version": data.get("Version"), "appName": "Jellyfin" if "jellyfin" in str(data.get("ProductName")).lower() else self.name, "name": data.get("ServerName")}

    async def libraries(self) -> list[Library]:
        return self._libraries((await self.get("/Library/VirtualFolders/Query") or {}).get("Items"))

    async def users(self) -> list[dict]:
        return (await self.get("/Users/Query") or {}).get("Items") or []

    async def say(self, session: str, text: str) -> None:
        await self.request("POST", f"/Sessions/{session}/Message", params={"Header": "TransArr", "Text": text, "TimeoutMs": 10_000})

    async def play(self, session: str, first: dict, tracks: dict) -> None:
        await self.request("POST", f"/Sessions/{session}/Playing", params=first, json=tracks, attempts=1)


SERVERS: dict[str, type[PlexClient] | type[JellyfinClient]] = {"plex": PlexClient, "jellyfin": JellyfinClient, "emby": EmbyClient}


def connected(store: Any, http: httpx.AsyncClient | None = None) -> list[PlexClient | JellyfinClient]:
    """The media servers that have an address and a key in Settings."""
    return [cls(store[f"{k}_url"], store[f"{k}_api_key"], client=http) for k, cls in SERVERS.items() if store[f"{k}_url"] and store[f"{k}_api_key"]]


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


# ---------------------------------------------------------------- what people are about to watch
@dataclass(frozen=True)
class Upcoming:
    """A movie or episode someone is about to watch, or asked for."""

    kind: str  # "movie" or "episode"
    file: str = ""  # the server's path to the video, matched by its file name
    tmdb: int | None = None
    tvdb: int | None = None  # the show's, for requests
    seasons: tuple[int, ...] = ()  # requested seasons; empty = all
    source: str = ""


def _plex_item(m: dict) -> Upcoming | None:
    kind = {"movie": "movie", "episode": "episode"}.get(m.get("type", ""))
    parts = [p.get("file", "") for media in m.get("Media", []) for p in media.get("Part", [])]
    return Upcoming(kind, parts[0], source="Plex On Deck") if kind and parts and parts[0] else None


async def plex_on_deck(client: PlexClient) -> list[Upcoming]:
    data = await client.get("/library/onDeck")
    return [u for m in (data or {}).get("MediaContainer", {}).get("Metadata", []) if (u := _plex_item(m))]


async def jellyfin_next_up(client: JellyfinClient, users: int = 5) -> list[Upcoming]:
    out: list[Upcoming] = []
    for u in (await client.users())[:users]:
        uid = u.get("Id")
        if not uid:
            continue
        nxt = await client.get("/Shows/NextUp", userId=uid, Fields="Path", Limit=30)
        resume = await client.get(f"/Users/{uid}/Items/Resume", Fields="Path", Limit=30)
        for it in (nxt or {}).get("Items", []) + (resume or {}).get("Items", []):
            kind = {"Movie": "movie", "Episode": "episode"}.get(it.get("Type", ""))
            if kind and it.get("Path"):
                out.append(Upcoming(kind, it["Path"], source=f"{client.name} Next Up"))
    return out


class OverseerrClient(ArrClient):
    """Overseerr or Jellyseerr: titles people asked for."""

    api_prefix = "/api/v1"
    key_header = "X-Api-Key"
    name = "Overseerr"

    async def system_status(self) -> dict:
        data = await self.get("/status")
        return {"version": (data or {}).get("version"), "appName": "Overseerr"}

    async def requested(self, since_iso: str) -> list[Upcoming]:
        data = await self.get("/request", take=100, filter="all", sort="added")
        out = []
        for r in (data or {}).get("results", []):
            if (r.get("createdAt") or "") < since_iso or r.get("status") == 3:  # 3: declined
                continue
            m = r.get("media") or {}
            if m.get("mediaType") == "movie" and m.get("tmdbId"):
                out.append(Upcoming("movie", tmdb=m["tmdbId"], source="Requested"))
            elif m.get("mediaType") == "tv" and m.get("tvdbId"):
                seasons = tuple(s.get("seasonNumber") for s in r.get("seasons") or [] if s.get("seasonNumber") is not None)
                out.append(Upcoming("show", tvdb=m["tvdbId"], seasons=seasons, source="Requested"))
        return out


# ---------------------------------------------------------------- what is on right now
@dataclass(frozen=True)
class Playing:
    """A video that is on somewhere, as the media server reports it."""

    server: str  # "Plex", "Jellyfin" or "Emby"
    session: str
    kind: str  # "movie" or "episode"
    file: str
    item: str  # the server's own id of the video
    position_ms: int
    duration_ms: int
    device: str
    paused: bool = False
    remote: bool = False  # it takes orders: Jellyfin and Emby can start the video again, Plex can stop it with a message
    media: str | None = None  # Jellyfin and Emby: which copy of the video
    audio: int | None = None  # the how-manieth sound track is on, counted from 0
    subtitle: int | None = None  # Jellyfin and Emby: number of the subtitle that is on
    mine: bool = False  # Plex: the server's owner is watching, whose account TransArr is connected with
    app: str = ""  # Plex: the app that plays it, such as "Plex for Apple TV" or "Infuse"


def _nth(streams: list[dict], kind: str, index: int | None) -> int | None:
    """Tracks are numbered anew when a subtitle is added, so remember "the second sound track" instead."""
    same = [s.get("Index") for s in streams if s.get("Type") == kind]
    return same.index(index) if index in same else None


async def plex_playing(client: PlexClient) -> list[Playing]:
    data = await client.get("/status/sessions")
    out = []
    for m in (data or {}).get("MediaContainer", {}).get("Metadata", []):
        kind = {"movie": "movie", "episode": "episode"}.get(m.get("type", ""))
        parts = [p["file"] for media in m.get("Media", []) for p in media.get("Part", []) if p.get("file")]
        if kind and not parts and m.get("ratingKey"):  # while Plex converts a video, its session may leave the file out
            parts = await plex_files(client, str(m["ratingKey"]), {str(p.get("id")) for media in m.get("Media", []) for p in media.get("Part", [])})
        player = m.get("Player") or {}
        if kind and parts:
            out.append(Playing(
                "Plex", str((m.get("Session") or {}).get("id") or m.get("sessionKey") or player.get("machineIdentifier") or ""), kind, parts[0],
                str(m.get("ratingKey") or ""), int(m.get("viewOffset") or 0), int(m.get("duration") or 0),
                player.get("title") or player.get("product") or "Plex", player.get("state") == "paused",
                bool((m.get("Session") or {}).get("id")), mine=str((m.get("User") or {}).get("id")) == "1",
                app=player.get("product") or "",
            ))
    return out


async def plex_files(client: PlexClient, item: str, ids: set[str]) -> list[str]:
    """The files of a video, the one that is on first."""
    data = await client.get(f"/library/metadata/{item}")
    parts = [p for m in (data or {}).get("MediaContainer", {}).get("Metadata", []) for media in m.get("Media", []) for p in media.get("Part", []) if p.get("file")]
    return [p["file"] for p in sorted(parts, key=lambda p: str(p.get("id")) not in ids)]


async def plex_subtitles(client: PlexClient, p: Playing) -> tuple[str, list[dict]]:
    """(the file's own id in Plex, its separate subtitle files)."""
    data = await client.get(f"/library/metadata/{p.item}")
    parts = [part for m in (data or {}).get("MediaContainer", {}).get("Metadata", []) for media in m.get("Media", []) for part in media.get("Part", [])]
    part = next((x for x in parts if x.get("file") == p.file), {})
    return str(part.get("id") or ""), [s for s in part.get("Stream", []) if s.get("streamType") == 3 and s.get("key")]


async def plex_look_again(client: PlexClient, item: str) -> None:
    await client.request("PUT", f"/library/metadata/{item}/refresh")


async def plex_choose(client: PlexClient, part: str, stream: str) -> None:
    """Remember this subtitle for the video. Counts for the Plex account that TransArr is connected with."""
    await client.request("PUT", f"/library/parts/{part}", params={"subtitleStreamID": stream, "allParts": 1})


async def plex_place(client: PlexClient, item: str) -> int:
    """Where the video would go on for the account TransArr is connected with, in milliseconds. 0: from the beginning."""
    data = await client.get(f"/library/metadata/{item}")
    return next((int(m.get("viewOffset") or 0) for m in (data or {}).get("MediaContainer", {}).get("Metadata", [])), 0)


async def plex_keep_place(client: PlexClient, item: str, position_ms: int) -> None:
    await client.request("GET", "/:/progress", params={"key": item, "identifier": "com.plexapp.plugins.library", "time": position_ms, "state": "stopped"}, attempts=1)


async def plex_stop(client: PlexClient, session: str, text: str) -> None:
    """Stop the video; the player shows the text."""
    await client.request("GET", "/status/sessions/terminate", params={"sessionId": session, "reason": text}, attempts=1)


async def jellyfin_playing(client: JellyfinClient) -> list[Playing]:
    out = []
    for s in await client.get("/Sessions") or []:
        it, state = s.get("NowPlayingItem") or {}, s.get("PlayState") or {}
        kind = {"Movie": "movie", "Episode": "episode"}.get(it.get("Type", ""))
        if not kind or not it.get("Id"):
            continue
        file = it.get("Path") or (await jellyfin_item(client, it["Id"])).get("Path") or ""
        if file:
            out.append(Playing(
                client.name, str(s.get("Id") or ""), kind, file, str(it["Id"]), int(state.get("PositionTicks") or 0) // 10_000,
                int(it.get("RunTimeTicks") or 0) // 10_000, s.get("DeviceName") or s.get("Client") or client.name, bool(state.get("IsPaused")),
                bool(s.get("SupportsMediaControl") or s.get("SupportsRemoteControl")), state.get("MediaSourceId"),
                _nth(it.get("MediaStreams") or [], "Audio", state.get("AudioStreamIndex")), state.get("SubtitleStreamIndex"),
            ))
    return out


async def jellyfin_item(client: JellyfinClient, item: str) -> dict:
    data = await client.get("/Items", Ids=item, Fields="Path,MediaStreams")
    return next(iter((data or {}).get("Items") or []), {})


async def jellyfin_look_again(client: JellyfinClient, item: str) -> None:
    """One video, at once. The usual "this folder changed" waits a minute before Jellyfin acts on it."""
    await client.request("POST", f"/Items/{item}/Refresh", params={"MetadataRefreshMode": "Default", "ImageRefreshMode": "Default"})


async def jellyfin_restart(client: JellyfinClient, p: Playing, streams: list[dict], subtitle: int) -> None:
    """Start the same video again at the same second, with this subtitle and the same sound track."""
    first = {"PlayCommand": "PlayNow", "ItemIds": p.item, "StartPositionTicks": p.position_ms * 10_000}
    tracks: dict = {"SubtitleStreamIndex": subtitle}
    sound = [s.get("Index") for s in streams if s.get("Type") == "Audio"]
    if p.audio is not None and p.audio < len(sound):
        tracks["AudioStreamIndex"] = sound[p.audio]
    if p.media:
        tracks["MediaSourceId"] = p.media
    await client.play(p.session, first, tracks)
