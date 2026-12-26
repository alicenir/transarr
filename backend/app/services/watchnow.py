"""Watch now (beta): the part of a film that is about to be watched is translated first, and saved before the rest.

A person presses the button, or (``watch_mode`` = auto) TransArr sees in Plex or Jellyfin that something is on without a
subtitle in the wanted language. The translator starts at that minute, saves what is ready and goes on. Players read a
subtitle file once, when the video starts, so what was saved later only shows after starting the video again. Jellyfin
can be asked to do that itself (``watch_reload``). Plex can stop the video and say that it is ready (``watch_stop``), and
a person presses play. ``watch_next`` avoids all of that: while an episode is on, the next ones are translated.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import logging
import time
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
from .translator import ACTIVE, FINISHED, Translator

log = logging.getLogger(__name__)

LOOK_EVERY = 8.0  # seconds between two looks at what is on. The second one starts it, so a mis-click is over by then
ALL_AGAIN = 3  # every third look also asks again about what was looked at before
NEARLY_OVER = 5 * 60_000  # nothing is started for the last five minutes
ENDING = "It's in its last five minutes."
SOON = "TransArr is about to look at it. Press Look again in a minute."
BEFORE_THE_END = 60_000  # load the rest this long before the loaded part runs out
PLACE_OFF = 30_000  # Plex saves the place now and then, so a small difference is normal
SEEN_LATELY = 90.0  # seconds: some players (Infuse) are not in every list of what is on
SPOKEN = (ArrError, httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError)


class CannotWatch(Exception):
    """Why it can't start, in words a person can act on. ``quiet``: nothing is wrong, so it isn't worth a line in the log."""

    def __init__(self, text: str, quiet: bool = False):
        super().__init__(text)
        self.quiet = quiet


class LimitReached(CannotWatch):
    """Nothing is wrong with the title: it only came after the last one allowed for a day."""


def nearly_over(position_ms: int, duration_ms: int) -> bool:
    """In its last five minutes, or the second half of something short. A player that has only just started may report a
    place or a length that can't be true (Infuse does); then the answer is no, and the next look sees the real one."""
    if duration_ms < 60_000 or position_ms > duration_ms + 60_000:
        return False
    return position_ms > max(duration_ms - NEARLY_OVER, duration_ms // 2)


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
    session: str
    until: int  # what the player has loaded reaches up to here
    away: int = 0  # looks since the video was stopped


class WatchNow:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore, automation: Automation, translator: Translator,
                 tell: Callable[[Movie | None, Episode | None, Show | None], Awaitable[None]], http: httpx.AsyncClient | None = None,
                 look_again: Callable[..., Awaitable[int]] | None = None):
        self.sessionmaker = sessionmaker
        self.store = store
        self.automation = automation
        self.translator = translator
        self.tell = tell  # Plex and Jellyfin look at the title's folder again
        self.http = http
        self.look_again = look_again  # list the title's folder: a subtitle may be gone or new since the last sync
        self.message: Callable[[int, int, int], None] | None = None  # (request, from, until): Telegram or Discord, set by main
        self.held: Callable[[int | None, int | None, str, str], None] | None = None  # (movie, episode, title, why): the limit stopped what is on
        self._held: dict[tuple[str, int], float] = {}  # said to the phone, once a day for each title
        self.pause = 3.0  # between two looks at whether the server or the player did what it was asked
        self._seen: dict[tuple[str, str, str], float] = {}  # (server, device, file): on in an earlier look. A mis-click is gone by the next one
        self._judged: set[tuple[str, str, str]] = set()  # looked at already: not opened again at every quick look
        self._deaf: set[tuple[str, str]] = set()  # (device, app): goes on playing when Plex tells it to stop
        self._holding: set[asyncio.Task] = set()
        self._begun: set[tuple[str, str, str, str, int]] = set()  # started for this viewing: once is enough
        self._why: dict[tuple[str, str, str], str] = {}  # what became of each video that is on, for Settings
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
        """For Settings: what is on, and whether TransArr knows the title."""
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
                            "app": p.app, "at": clock(p.position_ms), "can_reload": p.remote, "why": await self._now(session, o, p)})
        return out

    async def _now(self, session: AsyncSession, owner: Movie | Episode | None, p: ms.Playing) -> str | None:
        if owner is None:
            return None
        if await self._active(session, owner) is not None:
            return "Its translation is on its way."
        if self.store["watch_mode"] != "auto":
            return None
        if self.translator.paused:
            return "The queue is paused. Press Continue in Queue first."
        why = self._why.get((p.server, p.session, p.file), SOON)
        return SOON if why == ENDING and not nearly_over(p.position_ms, p.duration_ms) else why  # it was moved back since

    async def _refresh(self, owner: Movie | Episode) -> None:
        if self.look_again is not None:
            await self.look_again(**({"movie_id": owner.id} if isinstance(owner, Movie) else {"episode_id": owner.id}))

    async def _title(self, owner: Movie | Episode) -> str:
        if isinstance(owner, Movie):
            return movie_title(owner)
        async with self.sessionmaker() as session:
            return episode_title(await session.get(Show, owner.show_id), owner)

    # ------------------------------------------------------------------ starting
    async def start(self, movie_id: int | None = None, episode_id: int | None = None, trigger: str = "manual",
                    seen: ms.Playing | None = None) -> dict:
        if self.store["watch_mode"] == "off":
            raise CannotWatch("Watch now is switched off in Settings, Automation.")
        if self.translator.paused:
            raise CannotWatch("The queue is paused. Press Continue in Queue first.")
        if self.look_again is not None:
            await self.look_again(**({"movie_id": movie_id} if movie_id else {"episode_id": episode_id}))
        async with self.sessionmaker() as session:
            owner = await session.get(Movie, movie_id) if movie_id else await session.get(Episode, episode_id)
            if owner is None:
                raise CannotWatch("This title is no longer in the library.")
            s = self.store
            missing = missing_targets(owner.subtitles, s["target_languages"], s["first_target_only"], s["count_embedded_targets"])
            running = await self._active(session, owner)
        if running is None and not missing:
            raise CannotWatch("This title already has its subtitle.", quiet=True)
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
            opts = json.loads(req.options_json or "{}")
            if opts.get("provider_batch"):
                raise CannotWatch("This title was sent at half price and comes back later. Stop it in Queue first.")
            if "watch" not in opts:  # it was waiting in the queue, or is being translated in the usual order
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

    async def look(self, only_new: bool = False) -> int:
        """One look at what is on. Returns how many translations were started. ``only_new``: leave out what was judged before."""
        now = await self.playing()
        here = {(p.server, p.session, p.file) for p in now}
        self._begun = {b for b in self._begun if b[:3] in here}
        self._judged &= here
        self._why = {k: w for k, w in self._why.items() if k in here}
        keys = {(p.server, p.session, p.file): p for p in now if not p.paused}
        at = time.monotonic()
        self._seen = {k: t for k, t in self._seen.items() if at - t <= SEEN_LATELY}
        steady = {k: p for k, p in keys.items() if (p.server, p.device, p.file) in self._seen}
        self._seen.update({(p.server, p.device, p.file): at for p in keys.values()})
        started = 0
        for key, p in steady.items():
            if only_new and key in self._judged:
                continue
            self._judged.add(key)
            async with self.sessionmaker() as session:
                owner = owner_of(p.file, await self._owners(session))
                after = await self._after(session, owner) if self.store["watch_next"] and isinstance(owner, Episode) else []
            if owner is None:
                await self._say(key, _file(p.file), CannotWatch("It isn't in the library here. Sync movies and shows in Tasks, or check path mapping."))
                continue
            for o, on in [*([(owner, p)] if self.store["watch_mode"] == "auto" else []), *((e, None) for e in after)]:
                mark = (*key, type(o).__name__, o.id)
                if mark in self._begun:
                    continue
                try:
                    if await self._begin(o, on):
                        self._begun.add(mark)
                        started += 1
                        await self.translator.journal.note(
                            f"{await self._title(o)}: translation started by itself", "It is playing now." if on else "The episode before it is playing.", "translate")
                    if on:
                        self._why[key] = "Its translation started."
                except CannotWatch as e:
                    if on:
                        await self._say(key, await self._title(o), e)
                        if isinstance(e, LimitReached):
                            await self._tell_held(o, str(e))
                    else:
                        log.info("watch now: %s was not started: %s", _file(o.file_path or ""), e)
        return started

    async def _say(self, key: tuple[str, str, str], title: str, why: CannotWatch) -> None:
        """Once for each viewing and reason, so silence never has to be guessed at."""
        if self._why.get(key) == str(why):
            return
        self._why[key] = str(why)
        log.info("watch now: %s was not started: %s", title, why)
        if not why.quiet:
            await self.translator.journal.note(f"{title} is playing, but its translation did not start", str(why), "translate")

    async def _tell_held(self, o: Movie | Episode, why: str) -> None:
        mark, now = (type(o).__name__, o.id), time.monotonic()
        if self.held is None or now - self._held.get(mark, float("-inf")) < 86_400:
            return
        self._held[mark] = now
        self.held(o.id if isinstance(o, Movie) else None, o.id if isinstance(o, Episode) else None, await self._title(o), why)

    async def _after(self, session: AsyncSession, ep: Episode) -> list[Episode]:
        """The next episodes that are in the library, into the next season if need be."""
        rows = (await session.execute(select(Episode).where(Episode.show_id == ep.show_id, Episode.season_number > 0).order_by(
            Episode.season_number, Episode.episode_number))).scalars()
        later = [e for e in rows if (e.season_number, e.episode_number) > (ep.season_number, ep.episode_number)
                 and e.file_path and not e.file_missing and e.file_path != ep.file_path]
        return later[: int(self.store["watch_next_count"])] if ep.season_number > 0 else []

    async def _begin(self, owner: Movie | Episode, on: ms.Playing | None) -> bool:
        """Start a title without being asked: the one that is on, or (``on`` is None) an episode that comes after it.
        False: it is on its way already."""
        await self._refresh(owner)
        async with self.sessionmaker() as session:
            owner = await session.get(type(owner), owner.id) or owner
            running = await self._active(session, owner)
            if running is not None and (on is None or "watch" in json.loads(running.options_json or "{}")):
                return False
            if not await self._included(session, owner):
                raise CannotWatch("It's left out of automatic translation. Change that on its page.", quiet=True)
            if running is None:
                s = self.store
                if not missing_targets(owner.subtitles, s["target_languages"], s["first_target_only"], s["count_embedded_targets"]):
                    raise CannotWatch("It already has its subtitle.", quiet=True)
                if on is not None and nearly_over(on.position_ms, on.duration_ms):
                    raise CannotWatch(ENDING, quiet=True)
                day = datetime.now(timezone.utc) - timedelta(days=1)
                column = TranslationRequest.movie_id if isinstance(owner, Movie) else TranslationRequest.episode_id
                last = (await session.execute(select(TranslationRequest.status).where(
                    column == owner.id, TranslationRequest.status.in_(FINISHED), TranslationRequest.completed_at >= day,
                ).order_by(TranslationRequest.completed_at.desc(), TranslationRequest.id.desc()).limit(1))).scalar()
                # starting over with every press on play would only cost money; one that worked since then clears it
                if last == "failed":
                    raise CannotWatch("Its last translation failed, less than 24 hours ago. The Log says why. Open its page and start it under Watch now to try again.")
                if last == "cancelled":
                    raise CannotWatch("Its last translation was stopped, less than 24 hours ago. Open its page and start it under Watch now.")
                count = (await session.execute(select(func.count()).select_from(TranslationRequest).where(
                    TranslationRequest.trigger == "watch", TranslationRequest.created_at >= day))).scalar() or 0
                if count >= int(s["watch_per_day"]):
                    raise LimitReached(f"The limit of {s['watch_per_day']} a day is reached. You can raise it in Settings, Automation, Watch now.")
        if on is None:
            return await self._prepare(owner)  # type: ignore[arg-type]
        await self.start(owner.id if isinstance(owner, Movie) else None, owner.id if isinstance(owner, Episode) else None, "watch", on)
        return running is None

    async def _prepare(self, ep: Episode) -> bool:
        """An ordinary translation of the whole episode, before the rest of the queue."""
        s = self.store
        missing = missing_targets(ep.subtitles, s["target_languages"], s["first_target_only"], s["count_embedded_targets"])
        if not missing:
            return False
        d = await self.automation.queue_episode(ep.id, "watch", respect_rules=False, targets=missing[:1])
        if not d.specs:
            raise CannotWatch(d.reason or "a file with that name exists")
        async with self.sessionmaker() as session:
            req = await self._active(session, ep)
            if req is not None:
                req.queue_order = -1
                await session.commit()
        return True

    async def _included(self, session: AsyncSession, owner: Movie | Episode) -> bool:
        if isinstance(owner, Movie):
            return owner.include
        show, season = await session.get(Show, owner.show_id), await session.get(Season, owner.season_id)
        return bool(owner.include and show and show.include and season and season.include)

    def begin(self) -> None:
        self._loop = self._loop or asyncio.create_task(self._watch())

    async def _watch(self) -> None:
        for n in itertools.count(1):
            await asyncio.sleep(LOOK_EVERY)
            mode = self.store["watch_mode"]
            if mode == "off" or not (mode == "auto" or self.store["watch_next"]) or self.translator.paused:
                self._seen.clear()
                continue
            try:
                await self.look(only_new=n % ALL_AGAIN != 0)
            except Exception:  # noqa: BLE001 - one bad look must not end the watching
                log.exception("watch now: looking at what is on failed")

    async def stop(self) -> None:
        tasks = [t for t in (self._loop, *self._following.values(), *self._holding) if t]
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
        if owner is None or request_id in self._following or not (self._speaks("Jellyfin") or self._speaks("Plex")):
            return
        task = self._following[request_id] = asyncio.create_task(self._follow(req, owner, until, first, whole))
        task.add_done_callback(lambda _: self._following.pop(request_id, None))

    def _speaks(self, server: str) -> bool:
        """Can TransArr tell the person in front of that television anything?"""
        s = self.store
        return bool(s["jellyfin_url"] and s["jellyfin_api_key"]) if server == "Jellyfin" else bool(s["plex_url"] and s["plex_api_key"] and s["watch_stop"])

    async def _on(self, owner: Movie | Episode) -> dict[tuple[str, str, str], ms.Playing]:
        """Where this title is on: a television keeps its key when the video is stopped and started again."""
        return {(p.server, p.device, p.item): p for p in await self.playing() if self._speaks(p.server) and owner_of(p.file, [owner])}

    async def _follow(self, req: TranslationRequest, owner: Movie | Episode, until: int, first: bool, whole: bool) -> None:
        """A player loads the subtitle when the video starts. So: once when the first part is ready, and once more shortly
        before the loaded part runs out, not in the middle of a scene for nothing."""
        shown: dict[tuple[str, str, str], _Shown] = {}
        if first:
            for key, p in (await self._on(owner)).items():
                await self._show(p, req, until, whole, False)
                shown[key] = _Shown(p.session, until)
            if whole:
                return
        saved, whole = until if first else 0, False
        for _ in range(4 * 60 * 4):  # four hours at most
            await asyncio.sleep(self.pause * 5)
            before = (saved, whole)  # what a video that was started since the last look has loaded, at least
            async with self.sessionmaker() as session:
                now = await session.get(TranslationRequest, req.id)
                if now is None or now.status in ("failed", "cancelled"):
                    return
                saved = (json.loads(now.options_json or "{}").get("watch") or {}).get("until") or saved
                whole = now.status not in ACTIVE
            on = await self._on(owner)
            for key, p in on.items():
                x = shown.get(key)
                if x is None or x.away or x.session != p.session:  # started just now, by a person or because we asked
                    if before[1]:
                        shown.pop(key, None)  # it has all of it
                        continue
                    x = shown[key] = _Shown(p.session, before[0])
                if p.position_ms < x.until - BEFORE_THE_END or not (whole or saved > x.until):
                    continue
                await self._show(p, req, saved, whole, True)
                if whole:
                    del shown[key]
                else:
                    x.until = saved
            for key in [k for k in shown if k not in on]:
                shown[key].away += 1
                if shown[key].away > 40:  # ten minutes: not coming back
                    del shown[key]
            if whole and not shown:
                return

    async def _show(self, p: ms.Playing, req: TranslationRequest, until: int, whole: bool, more: bool) -> None:
        client = self._plex() if p.server == "Plex" else self._jellyfin()
        if client is None:
            return
        try:
            if p.server == "Plex":
                await self._show_plex(client, p, req, more)  # type: ignore[arg-type]
            else:
                await self._show_jellyfin(client, p, req, until, whole)  # type: ignore[arg-type]
        except SPOKEN as e:
            log.warning("watch now: %s could not be told about %s: %s", p.server, req.title, redact(str(e)))
        finally:
            await client.aclose()

    async def _show_plex(self, plex: ms.PlexClient, p: ms.Playing, req: TranslationRequest, more: bool) -> None:
        """Plex can't load a subtitle into a video that is on. It can stop the video and say why; play goes on from there."""
        if not p.remote:
            return
        await ms.plex_look_again(plex, p.item)
        lang = languages.name(req.target_lang)
        for _ in range(15):  # never stop a video before Plex knows the subtitle
            await asyncio.sleep(self.pause)
            part, streams = await ms.plex_subtitles(plex, p)
            mine = next((s for s in streams if languages.same_language(languages.normalize(s.get("languageTag") or s.get("languageCode") or ""), req.target_lang)), None)
            if mine is not None:
                break
        else:
            log.warning("watch now: Plex does not see the new subtitle of %s yet, so the video was left alone", req.title)
            return
        if part:
            await ms.plex_choose(plex, part, str(mine["id"]))
        p = next((x for x in await ms.plex_playing(plex) if x.session == p.session and x.item == p.item), None)  # where it is by now
        if p is None or (p.device, p.app) in self._deaf:
            return
        if await self._stop_plex(plex, p, f"Not an error: {'the rest of ' if more else ''}the {lang} subtitle is ready."):
            return
        self._deaf.add((p.device, p.app))
        todo = f"{p.app or 'This player'} doesn't stop when Plex asks it to. Stop the video and start it again to see the subtitle."
        self._why[(p.server, p.session, p.file)] = todo
        await self.translator.journal.note(f"{req.title}: the {lang} subtitle is ready, but {p.device} went on playing", todo, "translate")

    async def _stop_plex(self, plex: ms.PlexClient, p: ms.Playing, text: str) -> bool:
        """Stop it, and make sure that play goes on from here: a video that has only just started may lose its place.
        Some players put "Playback error" above the text, so the text itself says that nothing is wrong. It names the
        place too, for a player that starts from the beginning anyway. False: the player went on as if nothing was said."""
        await self._keep_place(plex, p)
        await ms.plex_stop(plex, p.session, f"{text} Press play to continue from {clock(p.position_ms)}.")
        for n in range(5):
            await asyncio.sleep(self.pause)
            now = await self._same(plex, p)
            if now is None:
                await self._keep_place(plex, p)
                task = asyncio.create_task(self._hold_place(p))
                self._holding.add(task)
                task.add_done_callback(self._holding.discard)
                return True
            if now.session != p.session:
                return n > 0  # on again within three seconds: that was the player, no person is that quick
        return False

    async def _same(self, plex: ms.PlexClient, p: ms.Playing) -> ms.Playing | None:
        return next((x for x in await ms.plex_playing(plex) if x.item == p.item and x.device == p.device), None)

    async def _hold_place(self, p: ms.Playing) -> None:
        """Until play is pressed, two minutes at most. The message stays on the television until someone closes it, and only
        then does the player report where it stopped, which can put the place back to the beginning."""
        plex = self._plex()
        if plex is None:
            return
        try:
            for _ in range(40):
                await asyncio.sleep(self.pause)
                now = await self._same(plex, p)
                if now is None:
                    await self._keep_place(plex, p)
                    continue
                if now.position_ms < p.position_ms - PLACE_OFF:
                    whose = "" if p.mine else " Someone else is watching, and TransArr can only keep the place for the Plex account it is connected with."
                    await self.translator.journal.note(f"{p.device} started again at {clock(now.position_ms)} instead of {clock(p.position_ms)}",
                                                       f"Skip to {clock(p.position_ms)} to go on from there.{whose}", "translate")
                return  # from here on it is the player's own business
        except SPOKEN as e:
            log.warning("watch now: Plex could not be asked whether the video is on again: %s", redact(str(e)))
        finally:
            await plex.aclose()

    async def _keep_place(self, plex: ms.PlexClient, p: ms.Playing) -> None:
        if not p.mine:  # another person's place can't be read or set, and must not end up in this account
            return
        try:
            place = await ms.plex_place(plex, p.item)
            if abs(place - p.position_ms) > PLACE_OFF:
                log.info("watch now: Plex would go on at %s instead of %s, corrected", clock(place), clock(p.position_ms))
                await ms.plex_keep_place(plex, p.item, p.position_ms)
        except SPOKEN as e:
            log.warning("watch now: the place in the video could not be kept: %s", redact(str(e)))

    async def _show_jellyfin(self, jelly: ms.JellyfinClient, p: ms.Playing, req: TranslationRequest, until: int, whole: bool) -> None:
        lang = languages.name(req.target_lang)
        await ms.jellyfin_look_again(jelly, p.item)
        if self.store["watch_reload"] and p.remote:
            for _ in range(15):
                await asyncio.sleep(self.pause)
                streams = (await ms.jellyfin_item(jelly, p.item)).get("MediaStreams") or []
                index = subtitle_in(streams, req.target_lang, req.output_path)
                if index is not None:
                    if await self._restart(jelly, p, streams, index):
                        return
                    break
            log.warning("watch now: %s did not load the subtitle by itself", p.device)
        ready = "is ready" if whole else f"is ready up to {clock(until)}"
        await ms.jellyfin_say(jelly, p.session, f"{lang} {ready}. Stop and resume to turn it on.")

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

    # ------------------------------------------------------------------ trying it on a television
    async def try_reload(self, session_id: str) -> bool:
        """Free, and changes no file: does this television do what we ask of it?"""
        p = next((x for x in await self.playing() if x.session == session_id), None)
        if p is None and self._silent:
            raise CannotWatch(f"{' and '.join(sorted(self._silent))} did not accept it. Check the connection in Settings, Connections.")
        if p is None:
            raise CannotWatch("Nothing is playing there any more.")
        client = self._plex() if p.server == "Plex" else self._jellyfin()
        if client is None:
            raise CannotWatch(f"Connect {p.server} in Settings, Connections first.")
        try:
            return await (self._try_plex(client, p) if p.server == "Plex" else self._try_jellyfin(client, p))  # type: ignore[arg-type]
        except SPOKEN as e:
            if p.server == "Plex":
                raise CannotWatch("Plex did not stop the video. Your Plex may not allow this without Plex Pass.") from e
            raise CannotWatch("Jellyfin did not accept it. Check the connection in Settings, Connections.") from e
        finally:
            await client.aclose()

    async def _try_plex(self, plex: ms.PlexClient, p: ms.Playing) -> bool:
        return await self._stop_plex(plex, p, "Not an error: this is a test by TransArr.")

    async def _try_jellyfin(self, jelly: ms.JellyfinClient, p: ms.Playing) -> bool:
        target = self.store["target_languages"][0]
        streams = (await ms.jellyfin_item(jelly, p.item)).get("MediaStreams") or []
        index = subtitle_in(streams, target)
        if index is None:
            raise CannotWatch(f"Play something that already has a {languages.name(target)} subtitle, then try again.")
        return await self._restart(jelly, p, streams, index)
