"""Watch now (beta): the part of a film that is about to be watched is translated first, and saved before the rest.

A person presses the button, or (``watch_mode`` = auto) TransAI sees in Plex or Jellyfin that something is on without a
subtitle in the wanted language. The translator starts at that minute, saves what is ready and goes on. Players read a
subtitle file once, when the video starts, so what was saved later only shows after starting the video again. Jellyfin
can be asked to do that itself (``watch_reload``); for Plex, a person stops and resumes.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath, PureWindowsPath

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .. import languages
from ..config import redact, register_secret
from ..connectors import mediaserver as ms
from ..connectors.base import ArrError
from ..models import Episode, Movie, Season, Show, TranslationRequest
from ..settings_store import SettingsStore
from .ahead import clock
from .automation import Automation, episode_title, movie_title
from .selection import missing_targets
from .translator import ACTIVE, Translator

log = logging.getLogger(__name__)

LOOK_EVERY = 20.0  # seconds between two looks at what is on
NEARLY_OVER = 5 * 60_000  # nothing is started for the last five minutes
BEFORE_THE_END = 60_000  # load the rest this long before the loaded part runs out
SPOKEN = (ArrError, httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError)


class CannotWatch(Exception):
    """Why it can't start, in words a person can act on."""


def _tail(path: str) -> tuple[str, str]:
    """(folder, file), lower case: servers see the same file under another path."""
    p = PureWindowsPath(path) if "\\" in path else PurePosixPath(path)
    return p.parent.name.lower(), p.name.lower()


def _file(path: str) -> str:
    return (PureWindowsPath(path) if "\\" in path else PurePosixPath(path)).name


def owner_of(file: str, owners: list[Movie | Episode]) -> Movie | Episode | None:
    """The title this file belongs to. Two with the same file name are told apart by their folder, or not at all."""
    folder, name = _tail(file)
    same = [o for o in owners if o.file_path and _tail(o.file_path)[1] == name]
    if len(same) > 1:
        same = [o for o in same if _tail(o.file_path or "")[0] == folder]
    return same[0] if len(same) == 1 else None


def subtitle_in(streams: list[dict], target: str, file: str | None = None) -> int | None:
    """The number Jellyfin gave to our file, or to any separate subtitle in that language."""
    subs = [s for s in streams if s.get("Type") == "Subtitle" and s.get("Index") is not None]
    if file:
        return next((s["Index"] for s in subs if s.get("Path") and _tail(s["Path"])[1] == _tail(file)[1]), None)
    mine = [s for s in subs if s.get("Language") and languages.same_language(languages.normalize(s["Language"]), target)]
    mine.sort(key=lambda s: not s.get("IsExternal"))
    return mine[0]["Index"] if mine else None


@dataclass
class _Shown:
    playing: ms.Playing
    until: int  # what the player has loaded reaches up to here


class WatchNow:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore, automation: Automation, translator: Translator,
                 tell: Callable[[Movie | None, Episode | None, Show | None], Awaitable[None]], http: httpx.AsyncClient | None = None):
        self.sessionmaker = sessionmaker
        self.store = store
        self.automation = automation
        self.translator = translator
        self.tell = tell  # Plex and Jellyfin look at the title's folder again
        self.http = http
        self.message: Callable[[int, int, int], None] | None = None  # (request, from, until): Telegram or Discord, set by main
        self.pause = 3.0  # between two looks at whether the server or the player did what it was asked
        self._seen: set[tuple[str, str, str]] = set()  # on during the last look: a mis-click is gone by the next one
        self._tried: set[tuple[str, str, str]] = set()
        self._silent: set[str] = set()  # servers that did not answer, so it is said once
        self._loop: asyncio.Task | None = None
        self._following: dict[int, asyncio.Task] = {}

    # ------------------------------------------------------------------ what is on
    def _plex(self) -> ms.PlexClient | None:
        s = self.store
        return ms.PlexClient(s["plex_url"], s["plex_api_key"], client=self.http) if s["plex_url"] and s["plex_api_key"] else None

    def _jellyfin(self) -> ms.JellyfinClient | None:
        s = self.store
        return ms.JellyfinClient(s["jellyfin_url"], s["jellyfin_api_key"], client=self.http) if s["jellyfin_url"] and s["jellyfin_api_key"] else None

    async def playing(self) -> list[ms.Playing]:
        out: list[ms.Playing] = []
        for client, ask in ((self._plex(), ms.plex_playing), (self._jellyfin(), ms.jellyfin_playing)):
            if client is None:
                continue
            register_secret(client.api_key)
            try:
                out += await ask(client)  # type: ignore[arg-type]
                self._silent.discard(client.name)
            except SPOKEN as e:
                if client.name not in self._silent:
                    log.warning("%s: could not see what is on: %s", client.name, redact(str(e)))
                self._silent.add(client.name)
            finally:
                await client.aclose()
        return out

    async def _owners(self, session: AsyncSession) -> list[Movie | Episode]:
        return [*(await session.execute(select(Movie))).scalars(), *(await session.execute(select(Episode))).scalars()]

    async def on_now(self) -> list[dict]:
        """For Settings: what is on, and whether TransAI knows the title."""
        now = await self.playing()
        if not now:
            return []
        async with self.sessionmaker() as session:
            owners = await self._owners(session)
            out = []
            for p in now:
                o = owner_of(p.file, owners)
                show = await session.get(Show, o.show_id) if isinstance(o, Episode) else None
                title = movie_title(o) if isinstance(o, Movie) else episode_title(show, o) if o and show else _file(p.file)
                href = f"/movie/{o.id}" if isinstance(o, Movie) else f"/show/{show.id}" if show else None
                out.append({"server": p.server, "session": p.session, "device": p.device, "title": title, "href": href,
                            "at": clock(p.position_ms), "can_reload": p.server == "Jellyfin" and p.remote})
        return out

    # ------------------------------------------------------------------ starting
    async def start(self, movie_id: int | None = None, episode_id: int | None = None, trigger: str = "manual",
                    seen: ms.Playing | None = None) -> dict:
        if self.store["watch_mode"] == "off":
            raise CannotWatch("Watch now is switched off in Settings, Automation.")
        if self.translator.paused:
            raise CannotWatch("The queue is paused. Press Continue in Queue first.")
        async with self.sessionmaker() as session:
            owner = await session.get(Movie, movie_id) if movie_id else await session.get(Episode, episode_id)
            if owner is None:
                raise CannotWatch("This title is no longer in the library.")
            s = self.store
            missing = missing_targets(owner.subtitles, s["target_languages"], s["first_target_only"], s["count_embedded_targets"])
            running = await self._active(session, owner)
        if running is None and not missing:
            raise CannotWatch("This title already has its subtitle.")
        if seen is None:  # it may be on already: begin at that minute
            seen = next((p for p in await self.playing() if owner_of(p.file, [owner])), None)
        at = max(0, seen.position_ms - 15_000) if seen else 0
        watch = {"from": at, "step": int(self.store["watch_minutes"]) * 60_000}
        if running is None:
            kw = {"respect_rules": False, "targets": missing[:1], "options": {"watch": watch}}
            a = self.automation
            d = await (a.queue_movie(owner.id, trigger, **kw) if isinstance(owner, Movie) else a.queue_episode(owner.id, trigger, **kw))
            if not d.specs:
                raise CannotWatch({
                    "no source subtitle": "There's no subtitle in your source languages to translate from.",
                    "file not found": "The video file can't be found. Check path mapping in Settings.",
                    "monthly budget reached": "The monthly budget is spent.",
                }.get(d.reason or "", "A subtitle file with that name already exists."))
        async with self.sessionmaker() as session:
            req = await self._active(session, owner)
            if req is None:  # so short that it is done already
                return {"id": None, "from": at}
            if self.translator.is_running(req.id) and running is not None:
                return {"id": req.id, "from": 0}  # on its way in the usual order; stopping it would only cost time
            opts = json.loads(req.options_json or "{}")
            if opts.get("provider_batch"):
                raise CannotWatch("This title was sent at half price and comes back later. Stop it in Queue first.")
            if "watch" not in opts:  # it was waiting in the queue
                req.options_json = json.dumps({**opts, "watch": watch})
            req.queue_order = -1  # after a restart it goes first too
            await session.commit()
            rid = req.id
        self.translator.run_first(rid)
        return {"id": rid, "from": at}

    async def _active(self, session: AsyncSession, owner: Movie | Episode) -> TranslationRequest | None:
        column = TranslationRequest.movie_id if isinstance(owner, Movie) else TranslationRequest.episode_id
        rows = (await session.execute(
            select(TranslationRequest).where(column == owner.id, TranslationRequest.status.in_(ACTIVE)).order_by(TranslationRequest.id)
        )).scalars()
        return next((r for r in rows if ".forced." not in r.output_path), None)

    async def look(self) -> int:
        """One look at what is on. Returns how many translations were started."""
        now = await self.playing()
        keys = {(p.server, p.session, p.file): p for p in now if not p.paused}
        # paused is still on; only what was stopped may be tried again later
        self._tried &= {(p.server, p.session, p.file) for p in now}
        fresh = {k: p for k, p in keys.items() if k in self._seen and k not in self._tried}
        self._seen = set(keys)
        started = 0
        for key, p in fresh.items():
            self._tried.add(key)
            if p.duration_ms and p.position_ms > p.duration_ms - NEARLY_OVER:
                continue
            async with self.sessionmaker() as session:
                owner = owner_of(p.file, await self._owners(session))
                if owner is None or not await self._included(session, owner) or await self._active(session, owner) is not None:
                    continue
                today = datetime.now(timezone.utc) - timedelta(days=1)
                count = (await session.execute(select(func.count()).select_from(TranslationRequest).where(
                    TranslationRequest.trigger == "watch", TranslationRequest.created_at >= today))).scalar() or 0
            if count >= int(self.store["watch_per_day"]):
                log.info("watch now: the limit of %s titles a day is reached", self.store["watch_per_day"])
                continue
            try:
                await self.start(owner.id if isinstance(owner, Movie) else None, owner.id if isinstance(owner, Episode) else None, "watch", p)
                started += 1
            except CannotWatch as e:
                log.info("watch now: %s was not started: %s", _file(p.file), e)
        return started

    async def _included(self, session: AsyncSession, owner: Movie | Episode) -> bool:
        if isinstance(owner, Movie):
            return owner.include
        show, season = await session.get(Show, owner.show_id), await session.get(Season, owner.season_id)
        return bool(owner.include and show and show.include and season and season.include)

    def begin(self) -> None:
        self._loop = self._loop or asyncio.create_task(self._watch())

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(LOOK_EVERY)
            if self.store["watch_mode"] != "auto" or self.translator.paused:
                self._seen.clear()
                continue
            try:
                await self.look()
            except Exception:  # noqa: BLE001 - one bad look must not end the watching
                log.exception("watch now: looking at what is on failed")

    async def stop(self) -> None:
        tasks = [t for t in (self._loop, *self._following.values()) if t]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._loop = None

    # ------------------------------------------------------------------ a part was saved
    async def saved(self, request_id: int, start: int, until: int, first: bool, whole: bool) -> None:
        """The translator saved the subtitle up to ``until``. ``whole``: that was all of it."""
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, request_id)
            if req is None:
                return
            movie = await session.get(Movie, req.movie_id) if req.movie_id else None
            ep = await session.get(Episode, req.episode_id) if req.episode_id else None
            show = await session.get(Show, ep.show_id) if ep else None
        owner = movie or ep
        if not whole:  # the whole one is told by the usual steps after writing
            await self.tell(movie, ep, show)
        if first and not whole and self.message is not None:
            self.message(request_id, start, until)
        jelly = self._jellyfin()
        if owner is None or jelly is None or not (first or whole):
            return
        try:
            on = [p for p in await self.playing() if p.server == "Jellyfin" and owner_of(p.file, [owner])]
            shown = [] if first else getattr(self._following.get(request_id), "shown", [])
            for p in on:
                if first or not any(x.playing.session == p.session for x in shown):
                    await self._show(jelly, p, req, until, whole)
                    shown.append(_Shown(p, until))
            if first and not whole and shown:
                task = asyncio.create_task(self._follow(request_id, owner))
                task.shown = shown  # type: ignore[attr-defined]
                self._following[request_id] = task
                task.add_done_callback(lambda _: self._following.pop(request_id, None))
        except SPOKEN as e:
            log.warning("watch now: Jellyfin could not be told about %s: %s", req.title, redact(str(e)))
        finally:
            await jelly.aclose()

    async def _show(self, jelly: ms.JellyfinClient, p: ms.Playing, req: TranslationRequest, until: int, whole: bool) -> bool:
        lang = languages.name(req.target_lang)
        await ms.jellyfin_look_again(jelly, p.item)
        if self.store["watch_reload"] and p.remote:
            for _ in range(15):
                await asyncio.sleep(self.pause)
                streams = (await ms.jellyfin_item(jelly, p.item)).get("MediaStreams") or []
                index = subtitle_in(streams, req.target_lang, req.output_path)
                if index is not None:
                    if await self._restart(jelly, p, streams, index):
                        return True
                    break
            log.warning("watch now: %s did not load the subtitle by itself", p.device)
        ready = "is ready" if whole else f"is ready up to {clock(until)}"
        await ms.jellyfin_say(jelly, p.session, f"{lang} {ready}. Stop and resume to turn it on.")
        return False

    async def _restart(self, jelly: ms.JellyfinClient, p: ms.Playing, streams: list[dict], index: int) -> bool:
        """Start the video again where it is, and see whether the player really shows the subtitle."""
        p = next((x for x in await ms.jellyfin_playing(jelly) if x.session == p.session and x.item == p.item), p)  # where it is by now
        await ms.jellyfin_restart(jelly, p, streams, index)
        for _ in range(5):
            await asyncio.sleep(self.pause)
            now = next((x for x in await ms.jellyfin_playing(jelly) if x.device == p.device and x.item == p.item), None)
            if now is not None and now.subtitle == index:
                return True
        return False

    async def _follow(self, request_id: int, owner: Movie | Episode) -> None:
        """The player loaded the first part. Load the rest shortly before that part runs out, not in the middle of a scene for nothing."""
        for _ in range(4 * 60 * 4):  # four hours at most
            await asyncio.sleep(self.pause * 5)
            async with self.sessionmaker() as session:
                req = await session.get(TranslationRequest, request_id)
                if req is None or req.status in ("failed", "cancelled"):
                    return
                watch = json.loads(req.options_json or "{}").get("watch") or {}
                whole = req.status not in ACTIVE
            shown: list[_Shown] = getattr(asyncio.current_task(), "shown", [])
            now = {p.session: p for p in await self.playing() if p.server == "Jellyfin" and owner_of(p.file, [owner])}
            shown[:] = [x for x in shown if x.playing.session in now]
            if not shown:
                return  # stopped: the next start reads the newest file
            saved = watch.get("until") or 0
            for x in list(shown):
                p = now[x.playing.session]
                if p.position_ms < x.until - BEFORE_THE_END or not (whole or saved > x.until):
                    continue
                jelly = self._jellyfin()
                if jelly is None:
                    return
                try:
                    await self._show(jelly, p, req, saved, whole)
                except SPOKEN as e:
                    log.warning("watch now: the rest of %s could not be loaded: %s", req.title, redact(str(e)))
                finally:
                    await jelly.aclose()
                if whole:
                    shown.remove(x)
                else:
                    x.until = saved
            if not shown:
                return

    # ------------------------------------------------------------------ trying it on a television
    async def try_reload(self, session_id: str) -> bool:
        """Free, and changes no file: start what is on again at the same second, with the subtitle it already has."""
        jelly = self._jellyfin()
        if jelly is None:
            raise CannotWatch("Connect Jellyfin in Settings, Connections first.")
        target = self.store["target_languages"][0]
        try:
            p = next((x for x in await ms.jellyfin_playing(jelly) if x.session == session_id), None)
            if p is None:
                raise CannotWatch("Nothing is playing there any more.")
            streams = (await ms.jellyfin_item(jelly, p.item)).get("MediaStreams") or []
            index = subtitle_in(streams, target)
            if index is None:
                raise CannotWatch(f"Play something that already has a {languages.name(target)} subtitle, then try again.")
            return await self._restart(jelly, p, streams, index)
        except SPOKEN as e:
            raise CannotWatch("Jellyfin did not accept it. Check the connection in Settings, Connections.") from e
        finally:
            await jelly.aclose()
