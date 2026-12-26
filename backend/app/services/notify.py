"""Messages to Telegram and Discord: a title is ready, something failed, a bulk translation ended.

Each message carries the poster, the numbers that matter, a sample line and a link back to TransArr.
Sending never holds up translating: messages go out in the background, and a channel that refuses
one is reported once in the log (and never notified about itself).
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .. import languages
from ..config import redact, register_secret
from ..connectors import probe as probe_mod
from ..models import Batch, Episode, Movie, Show, StatDaily, TranslationLine, TranslationRequest
from ..settings_store import SettingsStore
from . import artwork
from .ahead import clock
from .credit import model_name
from .journal import Journal, Problem

log = logging.getLogger(__name__)

GREEN, AMBER, RED, BLUE = 0x5FD08A, 0xF2B14C, 0xF07070, 0x8AB4FF
POSTER_MAX = 8_000_000


@dataclass
class Message:
    icon: str
    title: str
    headline: str  # one sentence under the title
    facts: list[tuple[str, str]] = field(default_factory=list)  # (label, value)
    quote: tuple[str, str, bool] | None = None  # (translated line, original, right to left)
    footer: str = ""
    link: str | None = None
    link_label: str = "Open in TransArr"
    poster_url: str | None = None
    color: int = BLUE


class SendError(Exception):
    """A channel refused a message, in words a person can act on."""


# ============================================================================ wording
def money(usd: float) -> str:
    return "free" if not usd else "under $0.01" if usd < 0.01 else f"${usd:.2f}"


def took(seconds: float) -> str:
    s = int(seconds)
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60:02d} s"
    return f"{s // 3600} h {s % 3600 // 60:02d} min"


def source_kind(source_path: str) -> str:
    video, stream = probe_mod.split_embedded_ref(source_path)
    if stream is not None:
        return "the subtitle track inside the video"
    parts = Path(video).name.lower().split(".")
    sdh = any(p in ("hi", "sdh", "cc") for p in parts[-4:-1])
    return f"{Path(video).name.split('.')[-3 if sdh else -2]}{'.hi' if sdh else ''}.{parts[-1]}" if len(parts) > 2 else Path(video).name


def sample(lines: list[TranslationLine]) -> TranslationLine | None:
    """A line that shows what the translation reads like: from the middle, a full sentence, not too long."""
    good = [ln for ln in lines if ln.target and ln.status in ("ok", "retried", "edited") and "\n" not in ln.source.strip()]
    middle = good[len(good) // 3: 2 * len(good) // 3] or good
    fits = [ln for ln in middle if 25 <= len(ln.source) <= 70 and not re.search(r"[\[\(♪<]", ln.source)]
    return max(fits or middle, key=lambda ln: len(ln.source), default=None)


def telegram_text(m: Message, limit: int) -> str:
    e = html.escape
    out = [f"{m.icon} <b>{e(m.title)}</b>", e(m.headline)]
    if m.facts:
        out.append("\n".join(f"{e(k)}: <b>{e(v)}</b>" for k, v in m.facts))
    if m.quote:
        out.append(f"<blockquote>{e(m.quote[0])}\n<i>{e(m.quote[1])}</i></blockquote>")
    if m.footer:
        out.append(f"<i>{e(m.footer)}</i>")
    text = "\n\n".join(out)
    while len(text) > limit and m.quote:  # a caption holds 1024 characters: the sample goes first
        m = Message(**{**m.__dict__, "quote": None})
        text = telegram_text(m, limit)
    return text[:limit]


def discord_embed(m: Message, has_image: bool) -> dict:
    desc = m.headline
    if m.quote:
        desc += f"\n\n> {m.quote[0]}\n> *{m.quote[1]}*"
    embed: dict = {"title": f"{m.icon} {m.title}"[:256], "description": desc[:4000], "color": m.color,
                   "fields": [{"name": k, "value": v[:1000], "inline": True} for k, v in m.facts][:25],
                   "timestamp": datetime.now(timezone.utc).isoformat()}
    if m.footer:
        embed["footer"] = {"text": m.footer[:2000]}
    if m.link:
        embed["url"] = m.link
    if has_image:
        embed["thumbnail"] = {"url": "attachment://poster.jpg"}
    return embed


# ============================================================================ sending
class Notifier:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore, http: httpx.AsyncClient | None = None):
        self.sessionmaker = sessionmaker
        self.store = store
        self.http = http or httpx.AsyncClient(timeout=20)
        self._own_http = http is None
        self.journal = Journal(sessionmaker)
        self._pending: set[asyncio.Task] = set()

    def channels(self) -> list[str]:
        s = self.store
        return [c for c, on in (("telegram", s["notify_telegram_token"] and s["notify_telegram_chat"]),
                                ("discord", s["notify_discord_webhook"])) if on]

    def later(self, make) -> None:
        """Build and send in the background; translating never waits for Telegram."""
        if not self.channels():
            return
        task = asyncio.create_task(self._send_all(make))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def drain(self) -> None:
        while self._pending:
            await asyncio.gather(*list(self._pending), return_exceptions=True)

    async def aclose(self) -> None:
        for t in list(self._pending):
            t.cancel()
        await asyncio.gather(*list(self._pending), return_exceptions=True)
        if self._own_http:
            await self.http.aclose()

    async def _send_all(self, make) -> None:
        try:
            message = await make()
        except Exception:  # noqa: BLE001 - a message is never worth breaking anything for
            log.exception("could not put a notification together")
            return
        if message is None:
            return
        image = await self.poster(message.poster_url)
        for channel in self.channels():
            try:
                await self.send(channel, message, image)
                await self.journal.resolve(f"notify:{channel}")
            except SendError as e:
                await self.journal.fail(Problem(f"{channel.title()} did not take a message", str(e), "notifications",
                                                None, None, f"notify:{channel}"), "notifications")

    async def poster(self, url: str | None) -> bytes | None:
        if not url:
            return None
        if kept := artwork.local_file(url):
            return await asyncio.to_thread(kept.read_bytes) if kept.is_file() else None
        try:
            r = await self.http.get(url, timeout=15, follow_redirects=True)
            if r.status_code == 200 and r.headers.get("content-type", "image/").startswith("image/") and len(r.content) < POSTER_MAX:
                return r.content
        except httpx.HTTPError as e:
            log.info("no poster for a notification: %s", redact(str(e)))
        return None

    async def send(self, channel: str, m: Message, image: bytes | None, settings: dict | None = None) -> None:
        s = {**{k: self.store[k] for k in ("notify_telegram_token", "notify_telegram_chat", "notify_discord_webhook")}, **(settings or {})}
        for v in s.values():
            register_secret(v)
        try:
            if channel == "telegram":
                await self._telegram(m, image, s["notify_telegram_token"], s["notify_telegram_chat"])
            else:
                await self._discord(m, image, s["notify_discord_webhook"])
        except httpx.HTTPError as e:
            raise SendError(f"{channel.title()} could not be reached. Check the internet connection of the computer TransArr runs on.") from e

    async def _telegram(self, m: Message, image: bytes | None, token: str, chat: str) -> None:
        base = f"https://api.telegram.org/bot{token}"
        keyboard = {"inline_keyboard": [[{"text": m.link_label, "url": m.link}]]} if m.link else None
        for attempt in (keyboard, None):
            if attempt is None and keyboard is not None and m.link:  # Telegram refuses some addresses for buttons
                m = Message(**{**m.__dict__, "footer": f"{m.footer}\n{m.link}".strip(), "link": None})
            extra = {"reply_markup": json.dumps(attempt)} if attempt else {}
            if image:
                r = await self.http.post(f"{base}/sendPhoto", data={"chat_id": chat, "caption": telegram_text(m, 1024),
                                         "parse_mode": "HTML", **extra}, files={"photo": ("poster.jpg", image, "image/jpeg")})
            else:
                r = await self.http.post(f"{base}/sendMessage", data={"chat_id": chat, "text": telegram_text(m, 4096),
                                         "parse_mode": "HTML", "link_preview_options": json.dumps({"is_disabled": True}), **extra})
            if r.status_code == 200:
                return
            why = _said(r)
            if r.status_code == 400 and attempt and re.search(r"button|url", why, re.I):
                continue
            raise SendError(_telegram_problem(r.status_code, why))
        raise SendError("Telegram refused the message.")

    async def _discord(self, m: Message, image: bytes | None, webhook: str) -> None:
        for link in (m.link, None):
            payload = {"username": "TransArr", "embeds": [discord_embed(Message(**{**m.__dict__, "link": link}), bool(image))]}
            files = {"files[0]": ("poster.jpg", image, "image/jpeg")} if image else None
            r = await self.http.post(webhook, params={"wait": "true"}, data={"payload_json": json.dumps(payload)}, files=files)
            if r.status_code in (200, 204):
                return
            if r.status_code == 400 and link and "url" in _said(r).lower():
                continue  # an address Discord doesn't accept as a link: send without it
            if r.status_code in (401, 403, 404):
                raise SendError("Discord doesn't know this webhook. Copy it again from the channel's settings, under Integrations.")
            if r.status_code == 429:
                raise SendError("Discord asked TransArr to slow down. The next message will try again.")
            raise SendError(f"Discord refused the message: {_said(r)}")
        raise SendError("Discord refused the message.")

    async def telegram_chats(self, token: str | None = None) -> list[dict]:
        """Chats that wrote to the bot lately, so nobody has to look up a chat number."""
        token = token or self.store["notify_telegram_token"]
        register_secret(token)
        try:
            r = await self.http.get(f"https://api.telegram.org/bot{token}/getUpdates", params={"limit": 100})
        except httpx.HTTPError as e:
            raise SendError("Telegram could not be reached. Check the internet connection of the computer TransArr runs on.") from e
        if r.status_code != 200:
            raise SendError(_telegram_problem(r.status_code, _said(r)))
        chats: dict[str, dict] = {}
        for u in r.json().get("result", []):
            for key in ("message", "channel_post", "my_chat_member", "edited_message"):
                c = (u.get(key) or {}).get("chat")
                if c:
                    name = c.get("title") or " ".join(x for x in (c.get("first_name"), c.get("last_name")) if x) or c.get("username") or "Chat"
                    chats[str(c["id"])] = {"id": str(c["id"]), "name": name, "kind": c.get("type", "")}
        return list(chats.values())

    # ------------------------------------------------------------------ what happened
    def translated(self, req: TranslationRequest) -> None:
        if not self.store["notify_done"] or (req.batch_id and not self.store["notify_batch_titles"]):
            return
        self.later(lambda: self.title_message(req.id))

    def watch_ready(self, request_id: int, start: int, until: int) -> None:
        if self.store["notify_watch"]:
            self.later(lambda: self.watch_message(request_id, start, until))

    def watch_held(self, movie_id: int | None, episode_id: int | None, title: str, why: str) -> None:
        if self.store["notify_watch_limit"]:
            self.later(lambda: self.held_message(movie_id, episode_id, title, why))

    async def held_message(self, movie_id: int | None, episode_id: int | None, title: str, why: str) -> Message:
        async with self.sessionmaker() as session:
            return Message("⏸️", title, f"It's playing now, but its translation did not start. {why}",
                           link=self._link("/settings/automation"), link_label="Open the limit", color=AMBER,
                           poster_url=await self._poster_of(session, movie_id, episode_id))

    async def watch_message(self, request_id: int, start: int, until: int) -> Message | None:
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, request_id)
            if req is None:
                return None
            lang = languages.name(req.target_lang)
            part = f"from {clock(start)} to {clock(until)}" if start else f"for the first {clock(until)}"
            return Message("▶️", req.title, f"{lang} is ready {part}. Start the video now, or stop and resume it, and choose {lang}.",
                           footer="The rest is being translated.", link=self._link(f"/check/{req.id}"),
                           poster_url=await self._poster_of(session, req.movie_id, req.episode_id))

    def batch_ended(self, batch_id: int) -> None:
        if self.store["notify_batches"]:
            self.later(lambda: self.batch_message(batch_id))

    def budget_near(self, b) -> None:  # noqa: ANN001 - a budget.Budget
        if self.store["notify_budget"]:
            self.later(lambda: self.budget_message(b))

    async def budget_message(self, b) -> Message:  # noqa: ANN001
        stops = "the queue pauses" if b.stops == "everything" else "automatic translation waits for next month"
        return Message("💰", "Monthly budget", f"{round(b.pct)}% of your ${b.limit:,.2f} budget is spent. At 100%, {stops}.",
                       [("Spent", f"${b.spent:,.2f}"), ("Budget", f"${b.limit:,.2f}")], None, "",
                       self._link("/settings/automation"), "Open the budget", None, AMBER)

    def problem(self, p: Problem, source: str) -> None:
        if source == "notifications":
            return
        request_id = int(p.key.split(":")[1]) if p.key and p.key.startswith("request:") else None
        if not self.store["notify_failed" if request_id else "notify_problems"]:
            return
        self.later(lambda: self.failure_message(p, request_id))

    def _link(self, path: str) -> str | None:
        base = self.store["public_url"]
        return f"{base}{path}" if base else None

    async def _poster_of(self, session: AsyncSession, movie_id: int | None, episode_id: int | None) -> str | None:
        if movie_id:
            m = await session.get(Movie, movie_id)
            return m.poster_url if m else None
        if episode_id:
            ep = await session.get(Episode, episode_id)
            show = await session.get(Show, ep.show_id) if ep else None
            return show.poster_url if show else None
        return None

    async def _month(self, session: AsyncSession) -> str:
        month = datetime.now().astimezone().strftime("%Y-%m")
        files, cost = (await session.execute(
            select(func.sum(StatDaily.files), func.sum(StatDaily.cost_usd)).where(StatDaily.date.like(f"{month}-%"))
        )).one()
        return f"This month: {files or 0} subtitle{'' if files == 1 else 's'}, {money(cost or 0)}" if files else ""

    async def title_message(self, request_id: int | None = None) -> Message | None:
        """A title is ready. Without an id: the latest finished one, for a test."""
        async with self.sessionmaker() as session:
            if request_id is None:
                request_id = (await session.execute(
                    select(TranslationRequest.id).where(TranslationRequest.status.in_(("completed", "needs_review")))
                    .order_by(TranslationRequest.completed_at.desc()).limit(1)
                )).scalar()
                if request_id is None:
                    return None
            req = await session.get(TranslationRequest, request_id)
            if req is None:
                return None
            lines = list((await session.execute(
                select(TranslationLine).where(TranslationLine.request_id == req.id).order_by(TranslationLine.position)
            )).scalars())
            lang = languages.name(req.target_lang)
            check = req.flagged_lines
            facts = [("Lines", f"{len(lines):,}"), ("To check", f"{check:,}" if check else "none"),
                     ("Cost", money(req.cost_usd or 0)), ("Model", model_name(req.model) or "—")]
            if req.started_at and req.completed_at:
                facts.append(("Took", took((_aware(req.completed_at) - _aware(req.started_at)).total_seconds())))
            timing = json.loads(req.options_json or "{}")
            if timing.get("moved"):
                facts.append(("Timing", "corrected to fit the video"))
            elif (timing.get("timing") or {}).get("state") == "ok":
                facts.append(("Timing", "fits the video"))
            facts.append(("From", source_kind(req.source_path)))
            line = sample(lines) if self.store["notify_sample_line"] else None
            return Message(
                "✅" if not check else "📝", req.title,
                f"{lang} subtitle is ready." + (f" {check:,} line{'' if check == 1 else 's'} worth a look." if check else ""),
                facts, (line.target.replace("\n", " "), line.source.replace("\n", " "), languages.is_rtl(req.target_lang)) if line else None,
                await self._month(session), self._link(f"/check/{req.id}"), "Check the lines" if check else "Open in TransArr",
                await self._poster_of(session, req.movie_id, req.episode_id), AMBER if check else GREEN,
            )

    async def failure_message(self, p: Problem, request_id: int | None) -> Message:
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, request_id) if request_id else None
            if req is None:
                return Message("⚠️", p.title, p.hint, link=self._link("/log"), link_label="Open the log", color=RED)
            facts = [("Done", f"{req.done_lines:,} of {req.total_lines:,} lines")] if req.total_lines else []
            if req.cost_usd:
                facts.append(("Spent", money(req.cost_usd)))
            return Message("❌", req.title, f"{p.title.removeprefix(req.title).strip(': ').capitalize() or 'Not translated'}. {p.hint}".strip(),
                           facts, footer="Finished lines are kept. Continue picks up where it stopped." if req.done_lines else "",
                           link=self._link(f"/check/{req.id}"), link_label="Open it",
                           poster_url=await self._poster_of(session, req.movie_id, req.episode_id), color=RED)

    async def batch_message(self, batch_id: int) -> Message | None:
        async with self.sessionmaker() as session:
            batch = await session.get(Batch, batch_id)
            if batch is None:
                return None
            reqs = list((await session.execute(select(TranslationRequest).where(TranslationRequest.batch_id == batch_id))).scalars())
            ready = [r for r in reqs if r.status in ("completed", "needs_review")]
            failed = sum(1 for r in reqs if r.status == "failed")
            cost = sum(r.cost_usd or 0 for r in reqs)
            facts = [("Ready", f"{len(ready)} of {len(reqs)}"), ("To check", f"{sum(r.flagged_lines for r in ready):,} lines"),
                     ("Cost", money(cost))]
            if failed:
                facts.append(("Failed", str(failed)))
            if batch.status == "done":
                if batch.finished_at:
                    facts.append(("Took", took((_aware(batch.finished_at) - _aware(batch.created_at)).total_seconds())))
                icon, head, color = "📦", "Bulk translation finished.", GREEN if not failed else AMBER
            elif batch.paused_reason == "cap":
                icon, head, color = "⏸️", f"Paused at your ${batch.cap_usd:g} spending limit. Raise it in the queue to go on.", AMBER
            else:
                return None
            first = next((r for r in ready + reqs), None)
            poster = await self._poster_of(session, first.movie_id, first.episode_id) if first else None
            return Message(icon, batch.title, head, facts, None, await self._month(session), self._link("/queue"),
                           "Open the queue", poster, color)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _said(r: httpx.Response) -> str:
    try:
        body = r.json()
        return str(body.get("description") or body.get("message") or body)[:300]
    except ValueError:
        return r.text[:300]


def _telegram_problem(status: int, why: str) -> str:
    if status in (401, 404):
        return "Telegram didn't accept the bot token. Copy it again from BotFather."
    if "chat not found" in why.lower():
        return "Telegram can't find this chat. Send your bot a message, then use Find my chat again."
    if status == 403:
        return "The bot isn't allowed to write in this chat. Start the bot, or add it to the group or channel."
    if status == 429:
        return "Telegram asked TransArr to slow down. The next message will try again."
    return f"Telegram refused the message: {why}"
