"""Translation requests: creation, the per-line pipeline, and the worker queue.

Lifecycle:  pending -> in_progress -> completed | needs_review | failed
            cancel  -> cancelled          restart while running -> resumed automatically

The queue is the database: requests with status ``pending`` whose batch (if any) is running. A pause, a
spending limit or a broken service puts a request back to ``pending`` with its finished lines.

Every cue is a ``TranslationLine``. ``run`` only translates lines whose status is ``pending``, so
resume (after cancel/failure/restart), retry (all lines reset) and "re-translate flagged" (flagged
lines reset) are the same code path. Lines are committed after every batch and streamed to the UI.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import hashlib
import json
import logging
import os
import tempfile
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .. import languages
from ..config import decrypt_secret, get_settings, redact
from ..connectors import probe as probe_mod
from ..models import (
    Batch, Episode, HumanArrival, Movie, Service, StatDaily, Subtitle, TranslationCache, TranslationLine, TranslationRequest, WrittenFile,
)
from ..settings_store import SettingsStore
from . import ahead, files, stats, story, sync, undo
from . import parser as P
from .align import Fit, align
from .credit import credit_text, free_slot
from .events import bus
from .glossary import GlossaryContext, load_glossary
from .journal import Journal, Problem, request_problem, service_problem
from .lang_detect import analyze_cues
from .prices import prices_for
from .router import (
    PROMPT_VERSION,
    AdapterRegistry,
    BatchCue,
    Completion,
    ProviderConfig,
    ProviderError,
    ProviderRouter,
    RefusedError,
    StopWork,
    Usage,
)
from .rtl_formatter import OutCue, format_text, repair_srt, write_ass, write_srt
from .listen import ListenError, is_sound
from .selection import pick_source
from .validator import SourceCue, validate_cue, without_next

log = logging.getLogger(__name__)

ACTIVE = ("pending", "in_progress")
FINISHED = ("completed", "needs_review", "failed", "cancelled")
RETRYABLE_FLAGS = ("service_error", "bad_json")
#: these never replace a subtitle someone else put there in the meantime
UNATTENDED = ("bulk", "automation", "webhook", "watch")
#: lines of context around a batch, per level (quick uses the numbers from the settings)
CONTEXT_LINES = {"scene": (12, 6), "full": (8, 4)}
PostWrite = Callable[[TranslationRequest], Awaitable[None]]


class UserError(RuntimeError):
    """A failure whose message is already written for people."""


class NoServiceError(UserError):
    pass


def _aware(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


class WaitingForBatch(Exception):
    """The first pass went out as a half-price batch job; look again later."""


BATCH_LOOK_AGAIN = timedelta(minutes=5)
BATCH_GIVE_UP = timedelta(hours=26)  # providers end a job after 24 hours


class ServiceDownError(UserError):
    """No service answered at all."""


@dataclass
class BatchMoney:
    """Live spending of one batch, shared by all requests running for it."""

    spent: float = 0.0
    cap: float | None = None
    running: int = 0
    largest: float = 0.0
    paused: str | None = None

    def add(self, cost: float) -> None:
        self.spent += cost
        self.largest = max(self.largest, cost)


def plain_error(e: BaseException) -> str:
    if isinstance(e, UserError):
        return str(e)
    if isinstance(e, OSError):
        return request_problem("", 0, e).hint
    return str(e) or type(e).__name__


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def cache_key(
    source_text: str, source_lang: str | None, target_lang: str, model: str, glossary_hash: str, story_hash: str = "",
    before: str = "", after: str = "",
) -> str:
    """The lines around are part of the key: "Are you ready?" is a different line when said to someone else."""
    parts = [source_text, source_lang or "", target_lang, model, PROMPT_VERSION, glossary_hash, story_hash, before, after]
    raw = "\x1f".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ============================================================================ creation
@dataclass
class RequestSpec:
    source_path: str  # sidecar path or 'video::stream=N'
    target_lang: str
    title: str
    media_type: str = "file"  # movie|episode|file
    movie_id: int | None = None
    episode_id: int | None = None
    video_path: str | None = None
    source_lang: str | None = None
    trigger: str = "manual"
    options: dict = field(default_factory=dict)  # {"sdh_mode": ...}
    source_caption: str | None = None  # none|sdh|forced; None = read it from the file name
    context_level: str | None = None  # quick|scene|full, None = the setting
    batch_id: int | None = None
    queue_order: int = 0


def output_path_for(store: SettingsStore, spec: RequestSpec) -> str:
    video, _ = probe_mod.split_embedded_ref(spec.source_path)
    video_path = spec.video_path or (video if Path(video).suffix.lower() in P.VIDEO_EXTS else None)
    ext = ".ass" if store["output_format"] == "ass" else ".srt"
    caption = spec.source_caption
    if caption is None:
        caption = "none" if _ is not None else P.parse_sidecar_name(video, Path(video_path).stem if video_path else "").caption
    # keeps sound descriptions from a subtitle for the hard of hearing: named like one (he.hi.srt)
    hi = caption == "sdh" and (spec.options.get("sdh_mode") or store["sdh_mode"]) == "translate"
    return str(P.derive_output_path(video, spec.target_lang, store["subtitle_tag"] or None, ext, video_path, hi,
                                    forced=caption == "forced"))


async def create_request(
    session: AsyncSession, store: SettingsStore, spec: RequestSpec
) -> tuple[TranslationRequest, bool]:
    """Create a request, or return the active one already writing the same output file."""
    target = languages.normalize(spec.target_lang)
    if not target:
        raise ValueError(f"unknown target language {spec.target_lang!r}")
    spec.target_lang = target
    out = output_path_for(store, spec)
    existing = (
        await session.execute(
            select(TranslationRequest)
            .where(TranslationRequest.output_path == out, TranslationRequest.status.in_(ACTIVE))
            .order_by(TranslationRequest.id.desc())
        )
    ).scalars().first()
    if existing:
        return existing, False
    req = TranslationRequest(
        media_type=spec.media_type,
        movie_id=spec.movie_id,
        episode_id=spec.episode_id,
        title=spec.title,
        source_path=spec.source_path,
        source_lang=spec.source_lang,
        target_lang=target,
        output_path=out,
        trigger=spec.trigger,
        options_json=json.dumps(spec.options) if spec.options else None,
        status="pending",
        context_level=spec.context_level or store["context_level"],
        batch_id=spec.batch_id,
        queue_order=spec.queue_order,
        video_path=spec.video_path,
        cost_usd=0.0,
    )
    session.add(req)
    await session.commit()
    await session.refresh(req)
    bus.publish("request.created", request_summary(req))
    return req, True


def failure(r: TranslationRequest) -> str | None:
    """What kind of failure this is, so the page can offer the right buttons: off, cut (the timing), language,
    no_service, service, source, halfway or other."""
    if r.status != "failed":
        return None
    opts = json.loads(r.options_json or "{}")
    if opts.get("why"):
        return opts["why"]
    state = (opts.get("timing") or {}).get("state")
    if not r.total_lines and state in ("off", "cut") and not opts.get("moved") and not opts.get("timing_go"):
        return state
    return "halfway" if r.done_lines else "other"


def _because(r: TranslationRequest, why: str | None) -> None:
    opts = json.loads(r.options_json or "{}")
    if opts.pop("why", None) or why:
        r.options_json = json.dumps({**opts, "why": why} if why else opts)


def chosen_first(configs: list[ProviderConfig], options_json: str | None) -> list[ProviderConfig]:
    """The service and model picked for this title go first; the other services still step in when it fails."""
    pick = json.loads(options_json or "{}").get("pick") or {}
    cfg = next((c for c in configs if c.id == pick.get("service")), None)
    if cfg is None:  # nothing picked, or the service was removed or switched off since
        return configs
    model = pick.get("model") or cfg.model_name
    if model != cfg.model_name:
        cost_in, cost_out = prices_for(cfg.vendor, model, 0, 0)
        cfg = dataclasses.replace(cfg, model_name=model, cost_per_1m_in=cost_in, cost_per_1m_out=cost_out)
    cfg = dataclasses.replace(cfg, position=min(c.position for c in configs) - 1)
    return [cfg, *(c for c in configs if c.id != cfg.id)]


def request_summary(r: TranslationRequest) -> dict:
    return {
        "id": r.id,
        "title": r.title,
        "media_type": r.media_type,
        "movie_id": r.movie_id,
        "episode_id": r.episode_id,
        "source_lang": r.source_lang,
        "target_lang": r.target_lang,
        "status": r.status,
        "progress": r.progress,
        "waiting_until": r.wait_until.isoformat() if r.wait_until else None,
        "from_sound": is_sound(r.source_path),
        "watch": json.loads(r.options_json or "{}").get("watch"),
        "done_lines": r.done_lines,
        "total_lines": r.total_lines,
        "flagged_lines": r.flagged_lines,
        "error": r.error,
        "problem": failure(r),
        "trigger": r.trigger,
        "context_level": r.context_level,
        "batch_id": r.batch_id,
        "cost_usd": round(r.cost_usd or 0, 4),
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "completed_at": r.completed_at.isoformat() if r.completed_at else None,
    }


async def load_service_configs(session: AsyncSession) -> list[ProviderConfig]:
    rows = (
        await session.execute(select(Service).where(Service.enabled.is_(True)).order_by(Service.position, Service.id))
    ).scalars()
    return [
        ProviderConfig(
            id=s.id,
            name=s.name,
            vendor=s.provider,
            model_name=s.model,
            api_key=decrypt_secret(s.api_key_enc),
            base_url=s.base_url,
            position=s.position,
            max_concurrency=s.max_concurrency,
            rpm_limit=s.rpm_limit,
            cost_per_1m_in=cost_in,
            cost_per_1m_out=cost_out,
        )
        for s in rows
        for cost_in, cost_out in [prices_for(s.provider, s.model, s.cost_per_1m_in, s.cost_per_1m_out)]
    ]


# ============================================================================ helpers
async def resolve_source(source_path: str, workdir: Path) -> P.ParsedSubtitle:
    video, stream = probe_mod.split_embedded_ref(source_path)
    p = Path(video)
    if not p.exists():
        raise FileNotFoundError(f"source not found: {video}")
    if stream is None:
        if p.suffix.lower() not in P.SUB_EXTS:
            raise ValueError(f"not a subtitle file: {p.name}")
        return P.parse_subtitle_file(p)
    out = await probe_mod.extract_subtitle(p, stream, workdir / f"stream{stream}.srt")
    return P.parse_subtitle_file(out)


def atomic_write(path: str | Path, content: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".transarr-", suffix=p.suffix, dir=p.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def source_stamp(source_path: str) -> str:
    """Changes when the subtitle file is replaced by another one."""
    st = Path(probe_mod.split_embedded_ref(source_path)[0]).stat()
    return f"{source_path}|{st.st_size}|{st.st_mtime_ns}"


def timing_view(req: TranslationRequest) -> dict | None:
    """What the check page shows about the timing. ``moved`` = the lines were corrected and can go back."""
    opts = json.loads(req.options_json or "{}")
    found = opts.get("timing")
    if not found and not opts.get("moved"):
        return None
    return {"state": found["state"] if found else None, "text": found["text"] if found else "", "moved": bool(opts.get("moved"))}


def needs_look(ln: TranslationLine) -> bool:
    """A line a person should check: not translated, a guess that could be wrong, or too fast to read."""
    if ln.reviewed or ln.status in ("edited", "passthrough", "pending"):
        return False
    return ln.status == "flagged" or any(w.startswith(("unsure:", "high_cps")) for w in (ln.warnings or "").split("|"))


def trim_repeats(lines: list[TranslationLine], target_lang: str) -> int:
    """Take the next subtitle's words out of lines that were given the whole sentence. Returns how many."""
    n = 0
    for ln, nxt in zip(lines, lines[1:]):
        if ln.reviewed or ln.status not in ("ok", "retried") or not ln.target or not nxt.target or nxt.status == "flagged":
            continue
        text = without_next(ln.source, nxt.source, ln.target, nxt.target)
        if text == ln.target:
            continue
        ln.target = text
        keep = [w for w in (ln.warnings or "").split("|") if w.startswith("unsure:")]
        ln.warnings = "|".join(validate_cue(SourceCue(ln.position, ln.source, ln.end_ms - ln.start_ms), text, target_lang).warnings + keep) or None
        n += 1
    return n


def render(req: TranslationRequest, lines: list[TranslationLine], store: SettingsStore) -> str:
    out: list[OutCue] = []
    for ln in sorted(lines, key=lambda x: x.position):
        if ln.end_ms <= 0:  # moved to before the video starts
            continue
        text = ln.target if ln.target else ln.source
        out.append(
            OutCue(
                max(0, ln.start_ms),
                ln.end_ms,
                format_text(text, req.target_lang, store["rtl_mode"], store["max_line_chars"], store["max_lines"]),
                prefix=ln.prefix or "",
                style=ln.style or "Default",
            )
        )
    if store["add_credit"]:
        start, end = free_slot([(c.start_ms, c.end_ms) for c in out])
        text = format_text(credit_text(req.target_lang, req.model), req.target_lang, store["rtl_mode"],
                           store["max_line_chars"], max(2, store["max_lines"]))
        out.append(OutCue(start, end, text))
        out.sort(key=lambda c: c.start_ms)  # stable: lines that start together keep their order
    if req.output_path.lower().endswith(".ass"):
        source = None
        video, stream = probe_mod.split_embedded_ref(req.source_path)
        if stream is None and video.lower().endswith((".ass", ".ssa")) and Path(video).exists():
            try:
                source = P.parse_subtitle_file(video).source
            except Exception:  # noqa: BLE001
                source = None
        return write_ass(out, req.target_lang, source)
    return write_srt(out, bom=store["write_bom"])


def dual_path(output_path: str) -> str:
    """Movie.he.srt -> Movie.he.dual.srt. Always SubRip: every player shows two lines of plain text."""
    p = Path(output_path)
    return str(p.with_name(f"{p.stem}.dual.srt"))


def render_dual(req: TranslationRequest, lines: list[TranslationLine], store: SettingsStore) -> str:
    """The translation and the original in one cue; the original is grey and slanted so the eye can skip it."""
    out: list[OutCue] = []
    chars, rows = store["max_line_chars"], store["max_lines"]
    for ln in sorted(lines, key=lambda x: x.position):
        if ln.end_ms <= 0:
            continue
        mine = format_text(ln.target or ln.source, req.target_lang, store["rtl_mode"], chars, rows)
        if not ln.target or ln.status == "passthrough" or ln.target.strip() == ln.source.strip():
            text = mine  # nothing to compare: music notes, names, lines left as they were
        else:
            original = format_text(P.strip_tags(ln.source), req.source_lang or "en", store["rtl_mode"], chars, rows)
            other = "\n".join(f'<font color="#c8c8c8"><i>{row}</i></font>' for row in original.split("\n"))
            text = f"{other}\n{mine}" if store["dual_original_on_top"] else f"{mine}\n{other}"
        out.append(OutCue(max(0, ln.start_ms), ln.end_ms, text))
    return write_srt(out, bom=store["write_bom"])


async def active_count(session: AsyncSession) -> int:
    return int(
        (await session.execute(select(func.count()).where(TranslationRequest.status.in_(ACTIVE)))).scalar() or 0
    )


# ============================================================================ the pipeline
class Translator:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        store: SettingsStore,
        registry: AdapterRegistry,
        post_write: list[PostWrite] | None = None,
        concurrency: int | None = None,
    ):
        self.sessionmaker = sessionmaker
        self.store = store
        self.registry = registry
        self.post_write = post_write if post_write is not None else []
        self.concurrency = concurrency or get_settings().worker_concurrency
        self.journal = Journal(sessionmaker)
        self._wake = asyncio.Event()
        self._picking = asyncio.Lock()
        self._running: dict[int, asyncio.Task] = {}
        self._cancelled: set[int] = set()
        self._phase: dict[int, str] = {}  # request id -> "extracting" (subtitles out of the video), "timing" or "reading" (the story)
        self._money: dict[int, BatchMoney] = {}
        self._workers: list[asyncio.Task] = []
        self.after_batch: list[Callable[[int], None]] = []  # a batch finished or stopped at its limit
        self._checks: dict[int, asyncio.Task] = {}  # timing checks of finished titles
        self._extras: set[asyncio.Task] = set()  # titles someone is watching: they don't wait for a free worker
        self.on_saved: Callable[[int, int, int, bool, bool], Awaitable[None]] | None = None  # Watch now: a part is on disk
        self.on_dropped: Callable[[TranslationRequest], Awaitable[None]] | None = None  # that part was taken away again
        self._stopping = False
        self._sleep: float | None = None
        self.listener = None  # subtitles from the sound (services/listen.py), set by main
        self.router_factory: Callable[[list[ProviderConfig], str, story.StoryContext], ProviderRouter] = self._default_router

    def _default_router(self, configs: list[ProviderConfig], target: str, ctx: story.StoryContext) -> ProviderRouter:
        s = self.store
        return self.registry.router_for(
            configs,
            target,
            primary_retries=s["primary_retries"],
            fallback_retries=s["fallback_retries"],
            enable_polish=s["proofread_enabled"],
            leak_threshold=s["leak_threshold"],
            max_line_chars=s["max_line_chars"],
            custom_instructions=s["custom_instructions"],
            background=ctx.background(),
            speakers=ctx.level != "quick",
            scene_notes=ctx.notes_for,
        )

    # ------------------------------------------------------------------ queue
    # The database is the queue: single requests first, then batches in their own order. Nothing is
    # lost on a restart, and pausing is only a matter of what may be picked next.
    async def enqueue(self, request_id: int | None = None) -> None:
        self._wake.set()
        await self._publish_active()

    def is_running(self, request_id: int) -> bool:
        return request_id in self._running

    def phase(self, request_id: int) -> str | None:
        return self._phase.get(request_id)

    def forget_pause(self, batch_id: int) -> None:
        """A paused batch goes on: load its limit and spending afresh."""
        self._money.pop(batch_id, None)

    @property
    def paused(self) -> bool:
        return bool(self.store["queue_paused"])

    async def pick(self) -> int | None:
        """The next request to work on, or None when there is nothing to do right now."""
        if self.paused:
            return None
        async with self.sessionmaker() as session:
            batches = {b.id: b for b in (await session.execute(select(Batch).where(Batch.status == "running"))).scalars()}
            now = utcnow()
            soonest = (await session.execute(select(func.min(TranslationRequest.wait_until)).where(
                TranslationRequest.status.in_(ACTIVE), TranslationRequest.wait_until > now))).scalar()
            self._sleep = max(1.0, (_aware(soonest) - now).total_seconds()) if soonest else None
            q = select(TranslationRequest.id, TranslationRequest.batch_id).where(
                TranslationRequest.status.in_(ACTIVE),
                TranslationRequest.id.not_in(self._running),
                or_(TranslationRequest.wait_until.is_(None), TranslationRequest.wait_until <= now),
                or_(TranslationRequest.batch_id.is_(None), TranslationRequest.batch_id.in_(batches)),
            ).order_by(
                TranslationRequest.batch_id.is_not(None), TranslationRequest.batch_id, TranslationRequest.queue_order,
                TranslationRequest.id,
            )
            busy = (
                await session.execute(select(TranslationRequest.batch_id).where(TranslationRequest.id.in_(self._running)))
            ).scalars().all()
            for rid, batch_id in await session.execute(q):
                batch = batches.get(batch_id) if batch_id else None
                if batch is not None and batch.pause_after is not None and batch_id in busy:
                    continue  # trying one title first: nothing next to it
                return rid
        return None

    async def _next(self) -> int:
        async with self._picking:
            while True:
                self._wake.clear()
                rid = await self.pick()
                if rid is not None and rid in self._running:  # run_first took it while we looked
                    continue
                if rid is not None:
                    self._running[rid] = asyncio.current_task()  # type: ignore[assignment]
                    return rid
                try:  # a batch job that is out wakes us when it is time to look at it again
                    await asyncio.wait_for(self._wake.wait(), timeout=self._sleep)
                except TimeoutError:
                    pass

    async def cancel(self, request_id: int) -> bool:
        task = self._running.get(request_id)
        if task is not None:
            self._cancelled.add(request_id)
            task.cancel()
            return True
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, request_id)
            if req is None or req.status not in ACTIVE:
                return False
            req.status, req.completed_at, req.wait_until = "cancelled", utcnow(), None
            await self._drop_ahead(session, req)
            await session.commit()
            self._publish(req)
        await self.cancel_provider_batch(req)
        await self._after_request(request_id)
        return True

    async def pause(self) -> None:
        """Requests in flight finish their answers, nothing new starts. Finished lines are kept."""
        await self.store.update({"queue_paused": True})
        bus.publish("queue.changed", {"paused": True})

    async def resume(self) -> None:
        await self.store.update({"queue_paused": False})
        bus.publish("queue.changed", {"paused": False})
        self._wake.set()

    async def recover(self) -> int:
        """Requests interrupted by a restart continue where they stopped (lines are persisted)."""
        async with self.sessionmaker() as session:
            reqs = list(
                (await session.execute(select(TranslationRequest).where(TranslationRequest.status.in_(ACTIVE)))).scalars()
            )
            for r in reqs:
                r.status = "pending"
            await session.commit()
        self._wake.set()
        return len(reqs)

    async def _worker(self, n: int) -> None:
        while True:
            await self._see_through(await self._next(), n)

    async def _see_through(self, request_id: int, n: int, task: asyncio.Task | None = None) -> None:
        task = task or asyncio.create_task(self.run(request_id))
        self._running[request_id] = task
        try:
            await task
        except asyncio.CancelledError:
            # Shutdown cancels the worker and its request together. Never swallow that: the worker
            # would loop forever, and the request must stay active so the next start resumes it.
            if self._stopping or request_id not in self._cancelled:
                raise
            await self._mark_cancelled(request_id)
        except Exception:  # noqa: BLE001
            log.exception("worker %d crashed on request %s", n, request_id)
        finally:
            self._cancelled.discard(request_id)
            self._running.pop(request_id, None)
            self._phase.pop(request_id, None)
        await self._after_request(request_id)

    def run_first(self, request_id: int) -> None:
        """Watch now: begin this one at once, beside whatever the workers are busy with."""
        if request_id in self._running or self.paused or self._stopping:
            return
        task = self._running[request_id] = asyncio.create_task(self.run(request_id))
        extra = asyncio.create_task(self._see_through(request_id, -1, task))
        self._extras.add(extra)
        extra.add_done_callback(self._extras.discard)

    def start(self) -> None:
        if not self._workers:
            self._stopping = False
            self._workers = [asyncio.create_task(self._worker(i)) for i in range(self.concurrency)]

    async def stop(self) -> None:
        self._stopping = True
        tasks = [*self._running.values(), *self._workers, *self._extras, *self._checks.values()]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._workers = []

    async def _mark_cancelled(self, request_id: int) -> None:
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, request_id)
            if req is not None and req.status in ACTIVE:
                req.status, req.completed_at = "cancelled", utcnow()
                await self._drop_ahead(session, req)
                await session.commit()
                self._publish(req)

    async def _publish_active(self) -> None:
        async with self.sessionmaker() as session:
            bus.publish("active.count", {"count": await active_count(session)})

    def _publish(self, req: TranslationRequest) -> None:
        bus.publish("request.progress", {**request_summary(req), "phase": self._phase.get(req.id)})

    async def _after_request(self, request_id: int) -> None:
        """Move its batch along: done, or paused after the trial title."""
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, request_id)
            batch = await session.get(Batch, req.batch_id) if req is not None and req.batch_id else None
            if batch is not None and batch.status == "running" and req is not None and req.status in FINISHED:
                rows = (
                    await session.execute(select(TranslationRequest.status).where(TranslationRequest.batch_id == batch.id))
                ).scalars().all()
                left = sum(1 for st in rows if st in ACTIVE)
                if not left:
                    batch.status, batch.finished_at = "done", utcnow()
                elif batch.pause_after is not None and len(rows) - left >= batch.pause_after:
                    batch.status, batch.paused_reason, batch.pause_after = "paused", "trial", None
                await session.commit()
                if batch.status == "done":
                    ready = sum(1 for st in rows if st in ("completed", "needs_review"))
                    await self.journal.note(f"{batch.title} finished", f"{ready} of {len(rows)} titles are ready", "queue")
                    self._money.pop(batch.id, None)
                    for hook in self.after_batch:
                        hook(batch.id)
            if batch is not None:
                bus.publish("batch.changed", {"id": batch.id, "status": batch.status})
        self._wake.set()
        await self._publish_active()

    # ------------------------------------------------------------------ spending
    async def _money_for(self, session: AsyncSession, batch: Batch) -> BatchMoney:
        money = self._money.get(batch.id)
        if money is None:
            spent = (
                await session.execute(
                    select(func.sum(TranslationRequest.cost_usd)).where(TranslationRequest.batch_id == batch.id)
                )
            ).scalar()
            money = self._money.setdefault(batch.id, BatchMoney(spent=float(spent or 0)))
        money.cap = batch.cap_usd
        return money

    def _guard(self, money: BatchMoney | None) -> Callable[[], AbstractContextManager[None]]:
        @contextmanager
        def guard() -> Iterator[None]:
            if self.paused:
                raise StopWork("user")
            if money is None:
                yield
                return
            if money.paused:
                raise StopWork(money.paused)
            # count what the requests in flight will probably cost, so the limit is not overshot
            if money.cap is not None and money.spent + money.largest * (money.running + 1) >= money.cap:
                money.paused = "cap"
                raise StopWork("cap")
            money.running += 1
            try:
                yield
            finally:
                money.running -= 1

        return guard

    # ------------------------------------------------------------------ run one request
    async def run(self, request_id: int) -> TranslationRequest | None:
        t0 = time.monotonic()
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, request_id)
            if req is None or req.status in ("cancelled",):
                return req
            title, router, money = req.title, None, None
            try:
                req.status, req.error, req.wait_until = "in_progress", None, None
                _because(req, None)
                req.started_at = req.started_at or utcnow()
                await session.commit()
                self._publish(req)

                lines = await self._ensure_lines(session, req)
                if req.status == "failed":
                    again = ("retry", str(req.id)) if timing_view(req) else (None, None)
                    problem = Problem(f"{title} was not translated", req.error or "", *again, req.source_path, f"request:{req.id}")
                    await self.journal.fail(problem, "translate")
                    return req
                # lines that failed only because a service was down get another chance
                for ln in lines:
                    if ln.status == "flagged" and ln.flag_reason in RETRYABLE_FLAGS:
                        ln.status = "pending"
                batch = await session.get(Batch, req.batch_id) if req.batch_id else None
                money = await self._money_for(session, batch) if batch else None
                await session.commit()

                episode = await session.get(Episode, req.episode_id) if req.episode_id else None
                show_id = episode.show_id if episode else None
                configs = chosen_first(await load_service_configs(session), req.options_json)
                if not configs:
                    raise NoServiceError("No AI service is set up yet. Add one in Settings.")
                if "watch" in json.loads(req.options_json or "{}"):
                    configs = [c.in_a_hurry(int(self.store["watch_at_once"])) for c in configs]
                usage = Usage(on_cost=money.add if money else None)
                base_cost = req.cost_usd or 0.0
                try:
                    if any(ln.status == "pending" for ln in lines):
                        ctx = await self._story(session, req, lines, configs, usage, money, show_id)
                        glossary = await load_glossary(session, req.target_lang, show_id=show_id, movie_id=req.movie_id)
                        router = self._router(configs, req.target_lang, ctx, money)
                        await self._translate(session, req, lines, router, glossary, ctx, usage, base_cost)
                finally:
                    req.cost_usd = round(base_cost + usage.cost_usd, 6)
                if router is not None:
                    await self._report_services(router)
                await self._finish(session, req, lines, usage, router)
            except asyncio.CancelledError:
                raise
            except StopWork as stop:
                await self._hold(session, request_id, str(stop))
            except WaitingForBatch:
                req.status, req.wait_until = "pending", utcnow() + BATCH_LOOK_AGAIN
                await session.commit()
                self._publish(req)
            except Exception as e:  # noqa: BLE001
                await session.rollback()
                req = await session.get(TranslationRequest, request_id)
                if req is None:
                    return None
                if isinstance(e, ServiceDownError) and req.batch_id:
                    # no point in failing sixty more titles for the same reason
                    if money is not None:
                        money.paused = "service"
                    await self._hold(session, request_id, "service")
                    return req
                log.warning("request %s failed: %s", request_id, redact(str(e)), exc_info=not isinstance(e, (OSError, UserError)))
                req.status, req.error, req.completed_at = "failed", redact(plain_error(e))[:2000], utcnow()
                _because(req, "no_service" if isinstance(e, NoServiceError) else "service" if isinstance(e, ServiceDownError)
                         else "source" if isinstance(e, (UserError, ListenError, OSError)) else None)
                await self._drop_ahead(session, req)
                await session.commit()
                self._publish(req)
                if isinstance(e, NoServiceError):
                    problem = Problem("No AI service is set up", "Add one in Settings, then try again.", "services", None, None, "services")
                else:
                    problem = request_problem(title, request_id, e, req.done_lines)
                    problem.hint = plain_error(e) if isinstance(e, UserError) else problem.hint
                if not isinstance(e, ServiceDownError):  # already reported under the service's own name
                    await self.journal.fail(problem, "translate")
            log.info("request %s %s in %.1fs", request_id, req.status, time.monotonic() - t0)
            return req

    async def _hold(self, session: AsyncSession, request_id: int, reason: str) -> None:
        """Put a request back in the queue with its finished lines; a batch pauses with it."""
        req = await session.get(TranslationRequest, request_id)
        if req is None:
            return
        req.status = "pending"
        if reason == "service":  # lines nobody translated are not progress
            mine = TranslationLine.request_id == req.id
            await session.execute(
                update(TranslationLine).where(mine, TranslationLine.status == "flagged", TranslationLine.flag_reason == "service_error")
                .values(status="pending")
            )
            req.done_lines = (
                await session.execute(select(func.count()).where(mine, TranslationLine.status != "pending"))
            ).scalar() or 0
            req.progress = int(100 * req.done_lines / req.total_lines) if req.total_lines else 0
        batch = await session.get(Batch, req.batch_id) if req.batch_id else None
        if batch is not None and reason in ("cap", "service") and batch.status == "running":
            batch.status, batch.paused_reason = "paused", reason
            bus.publish("batch.changed", {"id": batch.id, "status": "paused"})
            if reason == "cap":
                await self.journal.note(f"{batch.title} paused at your ${batch.cap_usd:g} limit",
                                        "Finished lines are kept. Raise the limit in Queue to go on.", "queue")
                for hook in self.after_batch:
                    hook(batch.id)
        await session.commit()
        self._publish(req)

    def _router(
        self, configs: list[ProviderConfig], target: str, ctx: story.StoryContext, money: BatchMoney | None
    ) -> ProviderRouter:
        router = self.router_factory(configs, target, ctx)
        router.guard = self._guard(money)
        return router

    async def _story(
        self, session: AsyncSession, req: TranslationRequest, lines: list[TranslationLine], configs: list[ProviderConfig],
        usage: Usage, money: BatchMoney | None, show_id: int | None,
    ) -> story.StoryContext:
        target, level = req.target_lang, req.context_level
        soon = "watch" in json.loads(req.options_json or "{}")  # someone is waiting: no time to read the whole film first
        if level == "full" and not soon and not await story.already_read(session, target, req.movie_id, req.episode_id):
            self._phase[req.id] = "reading"
            self._publish(req)
            try:
                reader = self._router(configs, target, story.StoryContext(level="quick"), money)
                await story.read_title(session, reader, usage, target, lines, req.movie_id, show_id, req.episode_id)
            except (ProviderError, ValueError) as e:
                # translating without the notes is still better than not translating
                log.warning("reading %s first did not work: %s", req.title, e)
                await session.rollback()
                await session.refresh(req)
                for ln in lines:
                    await session.refresh(ln)
                await self.journal.note(f"{req.title}: could not read the whole story first",
                                        "It was translated scene by scene instead.", "translate")
            finally:
                self._phase.pop(req.id, None)
                self._publish(req)
        return await story.load(session, target, level, req.movie_id, show_id, req.episode_id)

    async def read_story(self, target: str, movie_id: int | None = None, episode_id: int | None = None) -> None:
        """Read a title for its story and characters without translating it."""
        async with self.sessionmaker() as session:
            owner = await session.get(Movie, movie_id) if movie_id else await session.get(Episode, episode_id)
            if owner is None:
                raise UserError("This title is no longer in the library.")
            s = self.store
            source = pick_source(owner.subtitles, s["source_languages"], s["target_languages"], s["prefer_non_sdh_source"],
                                 s["use_embedded_subtitles"])
            if source is None:
                raise UserError("There is no subtitle to read for this title.")
            configs = await load_service_configs(session)
            if not configs:
                raise NoServiceError("No AI service is set up yet. Add one in Settings.")
            with tempfile.TemporaryDirectory(prefix="transarr-") as td:
                parsed = await resolve_source(source.path, Path(td))
            lines = [
                TranslationLine(position=i, start_ms=c.start_ms, end_ms=c.end_ms, source=c.text)
                for i, c in enumerate(P.apply_sdh_mode(parsed.cues, s["sdh_mode"]), start=1)
            ]
            usage = Usage()
            router = self.router_factory(configs, target, story.StoryContext(level="quick"))
            show_id = owner.show_id if isinstance(owner, Episode) else None
            try:
                await story.read_title(session, router, usage, target, lines, movie_id, show_id, episode_id)
            finally:
                await self._add_stats(session, 0, 0, usage.cost_usd, files=0)
                await session.commit()

    async def suggest_fix(self, request_id: int, line_id: int, kind: str) -> str:
        """A new version of one line; nothing is saved."""
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, request_id)
            line = await session.get(TranslationLine, line_id)
            if req is None or line is None or line.request_id != request_id:
                raise UserError("This line is no longer there.")
            around = list(
                (
                    await session.execute(
                        select(TranslationLine).where(
                            TranslationLine.request_id == request_id,
                            TranslationLine.position.between(line.position - 8, line.position + 5),
                        ).order_by(TranslationLine.position)
                    )
                ).scalars()
            )
            episode = await session.get(Episode, req.episode_id) if req.episode_id else None
            ctx = await story.load(session, req.target_lang, "scene", req.movie_id, episode.show_id if episode else None,
                                   req.episode_id)
            configs = await load_service_configs(session)
            if not configs:
                raise NoServiceError("No AI service is set up yet. Add one in Settings.")
            usage = Usage()
            router = self.router_factory(configs, req.target_lang, ctx)
            try:
                return await story.suggest_fix(router, usage, line, around, kind, ctx.background())
            finally:
                req.cost_usd = round((req.cost_usd or 0) + usage.cost_usd, 6)
                await self._add_stats(session, 0, 0, usage.cost_usd, files=0)
                await session.commit()

    async def _report_services(self, router: ProviderRouter) -> None:
        """A service that needs attention is worth knowing about even when another one stepped in."""
        for adapter in router.services:
            cfg, err = adapter.cfg, router.errors.get(adapter.cfg.id)
            if err is None:
                await self.journal.resolve(f"service:{cfg.id}")
            elif err.status in (400, 401, 402, 403, 404) and not isinstance(err, RefusedError):
                others = any(a.cfg.id not in router.errors for a in router.services)
                await self.journal.fail(service_problem(cfg.name, cfg.id, err.status, str(err), others), "services")

    async def prefer_file(self, session: AsyncSession, req: TranslationRequest) -> None:
        """Before anything was read: use a subtitle file instead of the track inside the video, if there is one."""
        if req.total_lines or (probe_mod.split_embedded_ref(req.source_path)[1] is None and not is_sound(req.source_path)):
            return
        owner = await session.get(Movie, req.movie_id) if req.movie_id else await session.get(Episode, req.episode_id) if req.episode_id else None
        if owner is None:
            return
        s = self.store
        best = pick_source(owner.subtitles, s["source_languages"], s["target_languages"], s["prefer_non_sdh_source"],
                           s["use_embedded_subtitles"])
        if best is not None and (best.kind == "sidecar" or is_sound(req.source_path)):  # a subtitle turned up meanwhile
            req.source_path, req.source_lang = best.path, best.lang

    async def use_track(self, session: AsyncSession, req: TranslationRequest) -> bool:
        """The subtitle file doesn't fit the sound: take the track inside the video in the same language, which does."""
        opts = json.loads(req.options_json or "{}")
        state = (opts.get("timing") or {}).get("state")
        if req.total_lines or state not in ("off", "cut") or opts.get("track_off") or not self.store["use_embedded_subtitles"]:
            return False
        if probe_mod.split_embedded_ref(req.source_path)[1] is not None or is_sound(req.source_path):
            return False
        column, owner = (Subtitle.movie_id, req.movie_id) if req.movie_id else (Subtitle.episode_id, req.episode_id)
        lang = req.source_lang or req.detected_lang
        if not owner or not lang:
            return False
        rows = (await session.execute(select(Subtitle).where(column == owner, Subtitle.kind == "embedded"))).scalars()
        track = pick_source(list(rows), [lang], [req.target_lang], self.store["prefer_non_sdh_source"])
        if track is None:
            return False
        req.source_path, req.source_lang = track.path, track.lang
        return True

    async def _ensure_lines(self, session: AsyncSession, req: TranslationRequest) -> list[TranslationLine]:
        lines = list(
            (
                await session.execute(
                    select(TranslationLine).where(TranslationLine.request_id == req.id).order_by(TranslationLine.position)
                )
            ).scalars()
        )
        if lines:
            return lines
        opts = json.loads(req.options_json or "{}")
        sound = is_sound(req.source_path)
        in_video = sound or probe_mod.split_embedded_ref(req.source_path)[1] is not None
        if in_video:
            self._phase[req.id] = "listening" if sound else "extracting"
            self._publish(req)
        try:
            with tempfile.TemporaryDirectory(prefix="transarr-") as td:
                if sound:
                    if self.listener is None:
                        raise UserError("Making subtitles from the sound is not set up.")
                    try:
                        spoken = await self.listener.transcribe(req.video_path or probe_mod.split_embedded_ref(req.source_path)[0],
                                                                Path(td), req.source_lang)
                    except ListenError as e:
                        raise UserError(str(e)) from e
                    parsed = self.listener.parse(spoken)
                    if spoken.cost_usd:
                        req.cost_usd = round((req.cost_usd or 0.0) + spoken.cost_usd, 6)
                        await self._add_stats(session, 0, 0, spoken.cost_usd, files=0)
                else:
                    parsed = await resolve_source(req.source_path, Path(td))
        finally:
            if in_video:
                self._phase.pop(req.id, None)
                self._publish(req)
        cues = P.apply_sdh_mode(parsed.cues, opts.get("sdh_mode") or self.store["sdh_mode"])
        if not cues:
            raise ValueError("The source subtitle has no usable lines.")
        for i, c in enumerate(cues, start=1):
            c.index = i
        report = await asyncio.to_thread(analyze_cues, cues, None, 0.5, req.target_lang)
        req.detected_lang = report.primary
        req.secondary_langs_json = json.dumps(report.secondary)
        req.source_lang = req.source_lang or report.primary
        if report.primary and languages.same_language(report.primary, req.target_lang):
            req.status, req.completed_at = "failed", utcnow()
            req.error = f"The source subtitle is already in {languages.name(req.target_lang)}."
            _because(req, "language")
            await session.commit()
            self._publish(req)
            return []
        move = await self._timing_first(req, cues, in_video)
        if req.status == "failed":
            if await self.use_track(session, req):
                req.status, req.error, req.completed_at = "in_progress", None, None
                await session.commit()
                await self.journal.note(f"{req.title}: used the subtitle inside the video",
                                        "The separate file doesn't fit this video.", "translate")
                return await self._ensure_lines(session, req)
            await session.commit()
            self._publish(req)
            return []
        for c in cues:
            lang = report.per_cue.get(c.index)
            needs = P.needs_translation(c.text) and not languages.same_language(lang, req.target_lang)
            session.add(
                TranslationLine(
                    request_id=req.id,
                    position=c.index,
                    start_ms=sync.moved(c.start_ms, move) if move else c.start_ms,
                    end_ms=sync.moved(c.end_ms, move) if move else c.end_ms,
                    source=c.text,
                    target=None if needs else c.text,
                    prefix=c.prefix,
                    style=c.style,
                    detected_lang=lang,
                    is_secondary=c.index in report.secondary_cues,
                    status="pending" if needs else "passthrough",
                )
            )
        req.total_lines = len(cues)
        await session.commit()
        return list(
            (
                await session.execute(
                    select(TranslationLine).where(TranslationLine.request_id == req.id).order_by(TranslationLine.position)
                )
            ).scalars()
        )

    # ------------------------------------------------------------------ timing
    async def track_lines(self, video: str, movie_id: int | None, episode_id: int | None, lang: str | None) -> list[sync.Line] | None:
        """The subtitle inside the video in this language. Its times are the right ones: it was made with the video."""
        s = self.store
        if not s["match_track"] or not s["use_embedded_subtitles"] or not lang or not (movie_id or episode_id):
            return None
        q = select(Subtitle).where(Subtitle.movie_id == movie_id if movie_id else Subtitle.episode_id == episode_id,
                                   Subtitle.kind == "embedded")
        async with self.sessionmaker() as session:
            rows = [r for r in (await session.execute(q)).scalars() if Path(probe_mod.split_embedded_ref(r.path)[0]) == Path(video)]
        track = pick_source(rows, [lang], [], s["prefer_non_sdh_source"])
        if track is None:
            return None
        try:
            with tempfile.TemporaryDirectory(prefix="transarr-") as td:
                cues = (await resolve_source(track.path, Path(td))).cues
        except Exception as e:  # noqa: BLE001  the sound can still tell
            log.warning("could not read the subtitle inside the video for its timing: %s", type(e).__name__)
            return None
        return [(c.start_ms, c.end_ms, c.text) for c in cues]

    async def compare_timing(
        self, video: str, lines: list[sync.Line], movie_id: int | None, episode_id: int | None, lang: str | None,
    ) -> tuple[Fit | sync.Timing, bool]:
        """Do these lines fit the video? To the millisecond when it has a subtitle inside with the same words, else by the sound.
        Also says whether that subtitle itself turned out not to fit the sound, so nobody takes its times."""
        track = await self.track_lines(video, movie_id, episode_id, lang)
        fit = await asyncio.to_thread(align, lines, track) if track else None
        if fit is None:
            return await sync.check(video, lines), False
        log.info("timing compared with the track in the video: %s, %d of %d lines, usually %d ms, %d at most, %.0f%% of the words",
                 fit.state, fit.changed, len(lines), fit.typical_ms, fit.most_ms, fit.share * 100)
        heard = await sync.check(video, track if fit.state == "off" else lines)
        if heard.state not in ("off", "cut"):
            return fit, False
        return (heard if fit.state == "ok" else await sync.check(video, lines)), True

    async def _timing_first(self, req: TranslationRequest, cues: list, in_video: bool) -> dict | None:
        """Before anything is paid for: does this subtitle fit the sound? Returns the correction to apply, if any.
        A subtitle that doesn't fit fails the request with the choice explained; continuing accepts it."""
        opts = json.loads(req.options_json or "{}")
        stamp = await asyncio.to_thread(source_stamp, req.source_path)
        # never checked, another file is there now, or the lines had times of their own and are read again
        if opts.get("timing_src") != stamp or "lines" in (opts.get("moved") or {}):
            for k in ("timing", "moved", "timing_go", "track_off"):
                opts.pop(k, None)
            # a track inside the video always fits; when someone waits to watch, the check comes afterwards
            if self.store["check_timing"] and req.video_path and not in_video and "watch" not in opts:
                self._phase[req.id] = "timing"
                self._publish(req)
                try:
                    found, opts["track_off"] = await self.compare_timing(
                        req.video_path, [(c.start_ms, c.end_ms, c.text) for c in cues], req.movie_id, req.episode_id,
                        req.source_lang or req.detected_lang)
                finally:
                    self._phase.pop(req.id, None)
                    self._publish(req)
                view = found.view()
                if isinstance(found, Fit):
                    if found.state == "off":  # nothing to ask: these are the right times
                        opts["moved"] = {"lines": [[c.start_ms, c.end_ms] for c in cues]}
                        for c, at in zip(cues, found.lines):
                            c.start_ms, c.end_ms = at
                        view.update(state="ok", text="The lines have the exact times of the subtitle inside the video.")
                    view.pop("lines")
                opts.update(timing=view, timing_src=stamp)
            req.options_json = json.dumps(opts)
        state = (opts.get("timing") or {}).get("state")
        if state in ("off", "cut") and not opts.get("moved") and not opts.get("timing_go"):
            then = ("It can be translated with the timing corrected." if state == "off" else
                    "A subtitle made for this exact video would be better.")
            req.status, req.completed_at = "failed", utcnow()
            req.error = f"{opts['timing']['text']} {then}"
        moved = opts.get("moved")
        return None if moved and "lines" in moved else moved

    @staticmethod
    def accept_timing(req: TranslationRequest, fix: bool = True) -> None:
        """The user continues with a subtitle that doesn't fit the sound: corrected where possible, or as it is."""
        opts = json.loads(req.options_json or "{}")
        found = opts.get("timing")
        if req.total_lines or not found or found["state"] not in ("off", "cut"):
            return
        if fix and found["state"] == "off":
            opts["moved"] = sync.combine(opts.get("moved"), found)
            opts.pop("timing")
        else:
            opts["timing_go"] = True
        req.options_json = json.dumps(opts)

    def start_timing_check(self, req: TranslationRequest) -> None:
        """Check a finished title. It takes up to a minute, so the answer arrives as an event."""
        if req.id not in self._checks:
            self._phase[req.id] = "timing"
            self._publish(req)
            task = self._checks[req.id] = asyncio.create_task(self._check_finished(req.id))
            task.add_done_callback(lambda t: t.cancelled() or t.exception() and log.warning("timing check failed: %s", t.exception()))

    async def check_timing_now(self, request_id: int) -> None:
        """The same check, waited for (after a video upgrade)."""
        self._phase[request_id] = "timing"
        await self._check_finished(request_id)

    async def _check_finished(self, request_id: int) -> None:
        try:
            async with self.sessionmaker() as session:
                req = await session.get(TranslationRequest, request_id)
                rows = (
                    await session.execute(
                        select(TranslationLine.start_ms, TranslationLine.end_ms, TranslationLine.source)
                        .where(TranslationLine.request_id == request_id).order_by(TranslationLine.position)
                    )
                ).all()
            found = None
            if req:
                found, _ = await self.compare_timing(req.video_path or "", [tuple(r) for r in rows], req.movie_id, req.episode_id,
                                                     req.source_lang or req.detected_lang)
        finally:
            self._checks.pop(request_id, None)
            self._phase.pop(request_id, None)
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, request_id)
            if req is None or found is None:
                return
            if req.status not in ACTIVE:  # started over meanwhile: that run checks for itself
                req.options_json = json.dumps({**json.loads(req.options_json or "{}"), "timing": found.view()})
                await session.commit()
            self._publish(req)

    async def move_lines(self, session: AsyncSession, req: TranslationRequest, back: bool = False) -> bool:
        """Correct the timing of a finished subtitle, or put it ``back``. False = the file isn't ours and was left alone."""
        opts = json.loads(req.options_json or "{}")
        found, before = opts.pop("timing", None), opts.pop("moved", None)
        move = before if back else found
        if move is None or not back and found["state"] != "off":
            raise UserError("There is nothing to correct. Check the timing first.")
        q = select(TranslationLine).where(TranslationLine.request_id == req.id).order_by(TranslationLine.position)
        lines = list((await session.execute(q)).scalars())
        places = move.get("lines")
        if places is not None and len(places) != len(lines):
            raise UserError("The lines changed since the timing was checked. Check it again first.")
        if not back:  # with times of its own for every line there is no sum to go back with, so the old times are kept
            if "lines" in (before or {}):
                opts["moved"] = before
            elif places is not None:
                opts["moved"] = {"lines": [[sync.moved(t, before, True) if before else t for t in (ln.start_ms, ln.end_ms)] for ln in lines]}
            else:
                opts["moved"] = sync.combine(before, found)
        for n, ln in enumerate(lines):
            ln.start_ms, ln.end_ms = places[n] if places is not None else (
                sync.moved(ln.start_ms, move, back), sync.moved(ln.end_ms, move, back))
        req.options_json = json.dumps(opts)
        return await self.rewrite_output(session, req)

    async def _translate(
        self,
        session: AsyncSession,
        req: TranslationRequest,
        lines: list[TranslationLine],
        router: ProviderRouter,
        glossary: GlossaryContext,
        ctx: story.StoryContext,
        usage: Usage,
        base_cost: float,
    ) -> None:
        s = self.store
        model = router.primary.cfg.model_name if router.primary else "none"
        req.model = model
        source_lang = req.detected_lang or req.source_lang
        by_pos = {ln.position: ln for ln in lines}
        order = [ln.position for ln in lines]

        def batch_cue(ln: TranslationLine) -> BatchCue:
            done = ln.status in ("ok", "retried", "edited", "passthrough")
            return BatchCue(
                ln.position, ln.source, ln.end_ms - ln.start_ms, ln.detected_lang, ln.is_secondary,
                ln.target if done else None,
            )

        # "Translate again": the same lines from the cache would be the very text that was not good enough
        fresh = bool(json.loads(req.options_json or "{}").get("fresh"))
        todo: list[TranslationLine] = []
        keys: dict[int, str] = {}
        for i, ln in enumerate(lines):
            if ln.status != "pending":
                continue
            before = lines[i - 1].source if i else ""
            after = lines[i + 1].source if i + 1 < len(lines) else ""
            k = cache_key(
                ln.source, ln.detected_lang or source_lang, req.target_lang, model, glossary.hash, ctx.hash, before, after
            )
            keys[ln.position] = k
            hit = None if fresh else await session.get(TranslationCache, k)
            if hit is not None and ln.flag_reason is None and ln.retry_count == 0:
                ln.target, ln.status, ln.cache_hit, ln.service_name = hit.translated_text, "ok", True, "cache"
                ln.speaker, ln.addressee, ln.warnings = hit.speaker, hit.addressee, hit.warnings
                continue
            todo.append(ln)
        await self._commit_progress(session, req, [ln for ln in lines if ln.cache_hit and ln.status == "ok"])
        await self._save_ahead(session, req, lines)

        batches = story.split_batches(todo, int(s["batch_size"]), by_scene=ctx.level != "quick")
        ctx_before, ctx_after = CONTEXT_LINES.get(ctx.level, (int(s["context_before"]), int(s["context_after"])))
        opts = json.loads(req.options_json or "{}")
        if opts.get("provider_batch") or (batches and self._half_price(req, router)):
            lookup = {p: batch_cue(by_pos[p]) for p in order}
            await self._provider_batch(session, req, opts, batches, lookup, order, by_pos, router, glossary, source_lang,
                                       usage, base_cost, keys, model, ctx_before, ctx_after)
            todo = [ln for ln in todo if ln.status == "pending"]  # what the job did not bring back goes the usual way
            batches = story.split_batches(todo, int(s["batch_size"]), by_scene=ctx.level != "quick")
        at_once = max(1, get_settings().batch_parallelism)
        if opts.get("watch"):
            batches = ahead.in_order(batches, opts["watch"]["from"])
            if router.primary and router.primary.cfg.hurry:
                at_once = max(at_once, router.primary.cfg.max_concurrency)
        sem = asyncio.Semaphore(at_once)
        write_lock = asyncio.Lock()

        async def one(batch: list[TranslationLine]) -> None:
            async with sem:
                lookup = {p: batch_cue(by_pos[p]) for p in order}
                outcomes = await router.translate_cues(
                    [lookup[ln.position] for ln in batch],
                    context_lookup=lookup,
                    all_ids=order,
                    source_lang=source_lang,
                    glossary=glossary,
                    usage=usage,
                    ctx_before=ctx_before,
                    ctx_after=ctx_after,
                )
            async with write_lock:
                for pos, o in outcomes.items():
                    ln = by_pos[pos]
                    ln.retry_count = (ln.retry_count or 0) + o.retry_count
                    ln.service_name = o.service_name
                    if o.status == "flagged":
                        ln.status, ln.flag_reason = "flagged", o.flag_reason
                        if o.text:
                            ln.target = o.text
                        continue
                    ln.target = o.text
                    ln.status = "retried" if ln.retry_count > 0 else "ok"
                    ln.flag_reason, ln.warnings = None, o.warnings[:300] if o.warnings else None
                    ln.speaker, ln.addressee = o.speaker, o.addressee
                    k = keys.get(pos)
                    if k and o.text:
                        await session.merge(
                            TranslationCache(
                                cache_key=k, target_lang=req.target_lang, model=model, translated_text=o.text,
                                speaker=o.speaker, addressee=o.addressee, warnings=ln.warnings,
                            )
                        )
                req.tokens_in, req.tokens_out = usage.tokens_in, usage.tokens_out
                req.cost_usd = round(base_cost + usage.cost_usd, 6)
                await self._commit_progress(session, req, batch)
                await self._save_ahead(session, req, lines)

        # let every answer that is already paid for arrive before stopping
        results = await asyncio.gather(*(one(b) for b in batches), return_exceptions=True)
        errors = [r for r in results if isinstance(r, BaseException)]
        for e in errors:
            if not isinstance(e, StopWork):
                raise e
        if any(ln.status == "pending" for ln in lines):
            raise errors[0] if errors else StopWork("user" if self.paused else "cap")

    def _half_price(self, req: TranslationRequest, router: ProviderRouter) -> bool:
        mode = self.store["batch_api"]
        if req.trigger == "watch" or "watch" in json.loads(req.options_json or "{}"):  # it would come back tomorrow
            return False
        if mode == "off" or router.primary is None or not router.primary.supports_batch:
            return False
        return mode == "everything" or req.trigger in ("automation", "webhook", "schedule") or req.batch_id is not None

    async def _provider_batch(self, session, req, opts, batches, lookup, order, by_pos, router, glossary, source_lang,  # noqa: ANN001
                              usage, base_cost, keys, model, ctx_before, ctx_after) -> None:
        """Send the first pass as one half-price job, or read it back when it is done. Raises WaitingForBatch."""
        pb = opts.get("provider_batch")
        if pb is None:
            chunks, items = {}, []
            for n, batch in enumerate(batches):
                cid = f"r{req.id}-{n}"
                cues = [lookup[ln.position] for ln in batch]
                items.append((cid, router.system, router.batch_prompt(cues, lookup, order, source_lang, glossary, ctx_before, ctx_after)))
                chunks[cid] = [ln.position for ln in batch]
            with router.guard():  # the spending limit and a pause still hold
                pass
            job = await router.primary.batch_submit(items)
            opts["provider_batch"] = {"service": router.primary.cfg.id, "job": job, "chunks": chunks, "sent": utcnow().isoformat()}
            req.options_json = json.dumps(opts)
            await session.commit()
            log.info("request %s: %d parts sent as a half-price batch job", req.id, len(items))
            raise WaitingForBatch()
        adapter = next((a for a in router.services if a.cfg.id == pb["service"]), None)
        state = "failed"
        if adapter is not None:
            try:
                state = await adapter.batch_state(pb["job"])
            except ProviderError as e:
                log.warning("request %s: batch job could not be checked: %s", req.id, redact(str(e)))
                state = "running"
        if state == "running":
            if utcnow() - _aware(datetime.fromisoformat(pb["sent"])) < BATCH_GIVE_UP:
                raise WaitingForBatch()
            if adapter is not None:
                with contextlib.suppress(ProviderError):
                    await adapter.batch_cancel(pb["job"])
            state = "failed"
        if state == "done" and adapter is not None:
            results = await adapter.batch_results(pb["job"])
            half = dataclasses.replace(adapter.cfg, cost_per_1m_in=adapter.cfg.cost_per_1m_in / 2,
                                       cost_per_1m_out=adapter.cfg.cost_per_1m_out / 2)
            changed = []
            for cid, positions in pb["chunks"].items():
                r = results.get(cid)
                if not isinstance(r, Completion):
                    continue
                usage.add(half, r)
                for pos, o in router.judge(adapter.cfg.name, [lookup[p] for p in positions if p in lookup], r.text, glossary).items():
                    ln = by_pos.get(pos)
                    if ln is None or ln.status != "pending":
                        continue
                    ln.target, ln.status, ln.service_name = o.text, "ok", o.service_name
                    ln.flag_reason, ln.warnings = None, o.warnings[:300] if o.warnings else None
                    ln.speaker, ln.addressee = o.speaker, o.addressee
                    changed.append(ln)
                    if (k := keys.get(pos)) and o.text:
                        await session.merge(TranslationCache(cache_key=k, target_lang=req.target_lang, model=model, translated_text=o.text,
                                                             speaker=o.speaker, addressee=o.addressee, warnings=ln.warnings))
            req.tokens_in, req.tokens_out = usage.tokens_in, usage.tokens_out
            req.cost_usd = round(base_cost + usage.cost_usd, 6)
            log.info("request %s: %d lines came back from the half-price batch job", req.id, len(changed))
        else:
            changed = []
            log.warning("request %s: the half-price batch job did not finish; translating the usual way", req.id)
        opts.pop("provider_batch", None)
        req.options_json = json.dumps(opts)
        await self._commit_progress(session, req, changed)

    async def cancel_provider_batch(self, req: TranslationRequest) -> None:
        """Best effort: a job that is out for a request someone stopped."""
        pb = json.loads(req.options_json or "{}").get("provider_batch")
        if not pb:
            return
        async with self.sessionmaker() as session:
            cfg = next((c for c in await load_service_configs(session) if c.id == pb["service"]), None)
        if cfg is not None:
            with contextlib.suppress(ProviderError):
                await self.registry.get(cfg).batch_cancel(pb["job"])

    async def _commit_progress(self, session: AsyncSession, req: TranslationRequest, changed: list[TranslationLine]) -> None:
        await session.flush()  # count must include the changes of this batch
        done = (
            await session.execute(
                select(func.count()).where(TranslationLine.request_id == req.id, TranslationLine.status != "pending")
            )
        ).scalar() or 0
        req.done_lines = int(done)
        req.progress = int(100 * req.done_lines / req.total_lines) if req.total_lines else 0
        await session.commit()
        for ln in changed:
            bus.publish(
                "request.line",
                {
                    "request_id": req.id,
                    "position": ln.position,
                    "start_ms": ln.start_ms,
                    "end_ms": ln.end_ms,
                    "source": ln.source,
                    "target": ln.target,
                    "status": ln.status,
                    "service_name": ln.service_name,
                    "flag_reason": ln.flag_reason,
                },
            )
        self._publish(req)

    async def _finish(
        self, session: AsyncSession, req: TranslationRequest, lines: list[TranslationLine], usage: Usage,
        router: ProviderRouter | None,
    ) -> None:
        trim_repeats(lines, req.target_lang)
        translatable = [ln for ln in lines if ln.status != "passthrough"]
        flagged = [ln for ln in translatable if ln.status == "flagged"]
        good = [ln for ln in translatable if ln.status in ("ok", "retried", "edited")]
        to_check = sum(1 for ln in lines if needs_look(ln))
        req.flagged_lines = to_check
        if translatable and not good:
            await session.commit()
            if {ln.flag_reason for ln in flagged} == {"service_error"}:
                if router is not None:
                    for adapter in router.services:
                        err = router.errors.get(adapter.cfg.id)
                        if err is not None:
                            await self.journal.fail(
                                service_problem(adapter.cfg.name, adapter.cfg.id, err.status, str(err), False), "services"
                            )
                raise ServiceDownError("No AI service answered. Check your services in Settings, then try again.")
            raise UserError("The AI service did not return a usable translation. Try again, or try another model.")
        await session.refresh(req, ["options_json"])
        written = await self._write(session, req, lines)
        opts = json.loads(req.options_json or "{}")
        watch = opts.pop("watch", None)
        if watch:
            req.options_json = json.dumps(opts)
        req.status = "needs_review" if to_check else "completed"
        req.completed_at = utcnow()
        req.progress = 100
        await self._add_stats(session, len(good), sum(len(ln.source) for ln in good), usage.cost_usd)
        await stats.tally(session, req, len(good), to_check, sum(1 for ln in good if ln.cache_hit), usage.cost_usd)
        await session.commit()
        self._publish(req)
        await self.journal.resolve(f"request:{req.id}", "services")
        if not written:
            await self.journal.note(f"{req.title}: kept the subtitle that was already there",
                                    "It appeared while TransArr was translating.", "translate")
            return
        cost = f", ${req.cost_usd:.2f}" if req.cost_usd else ""
        check = f", {to_check} to check" if to_check else ""
        await self.journal.note(f"{req.title} is ready", f"{len(lines):,} lines{check}{cost}", "translate")
        for hook in self.post_write:
            try:
                await hook(req)
            except Exception as e:  # noqa: BLE001
                log.warning("post-write hook failed for request %s: %s", req.id, redact(str(e)))
        if watch:
            self._tell_saved(req, watch, max(ln.end_ms for ln in lines), "until" not in watch, True)
            if self.store["check_timing"] and req.video_path and probe_mod.split_embedded_ref(req.source_path)[1] is None and not is_sound(req.source_path):
                self.start_timing_check(req)

    # ------------------------------------------------------------------ Watch now
    def _tell_saved(self, req: TranslationRequest, watch: dict, until: int, first: bool, whole: bool) -> None:
        """In the background: translating never waits for a television."""
        if self.on_saved is None:
            return
        task = asyncio.create_task(self.on_saved(req.id, watch["from"], until, first, whole))
        self._extras.add(task)
        task.add_done_callback(self._extras.discard)
        task.add_done_callback(lambda t: t.cancelled() or t.exception() and log.warning("watch now: %s", redact(str(t.exception()))))

    async def _save_ahead(self, session: AsyncSession, req: TranslationRequest, lines: list[TranslationLine]) -> None:
        """Save what can be watched already; the lines after it are still in their own language. Never over a file that was there."""
        if not any(ln.status == "pending" for ln in lines):
            return  # with nothing left to do, the finished subtitle is saved right after this
        await session.refresh(req, ["options_json"])  # someone may have started watching it in the meantime
        opts = json.loads(req.options_json or "{}")
        watch = opts.get("watch")
        if not watch or watch.get("blocked"):
            return
        had = watch.get("until")
        until = ahead.ready_until(lines, watch["from"])
        if not ahead.worth_saving(until, had or watch["from"], watch["step"], max(ln.end_ms for ln in lines)):
            return
        there = await asyncio.to_thread(Path(req.output_path).exists)
        if (there and had is None) or await files.is_foreign(session, req.output_path):
            watch["blocked"] = True
        else:
            await asyncio.to_thread(atomic_write, req.output_path, render(req, lines, self.store))
            await files.remember(session, req)
            watch["until"] = until
        req.options_json = json.dumps(opts)
        await session.commit()
        self._publish(req)
        if not watch.get("blocked"):
            self._tell_saved(req, watch, until, had is None, False)

    async def _drop_ahead(self, session: AsyncSession, req: TranslationRequest) -> None:
        """It stopped halfway: half a translation must not stay behind under the name of a whole one. The caller commits."""
        opts = json.loads(req.options_json or "{}")
        if (opts.get("watch") or {}).pop("until", None) is None:
            return
        req.options_json = json.dumps(opts)
        row = await session.get(WrittenFile, req.output_path)
        if row is None or await files.is_foreign(session, req.output_path):
            return
        await asyncio.to_thread(Path(req.output_path).unlink, True)
        await session.delete(row)
        if self.on_dropped is not None:
            task = asyncio.create_task(self.on_dropped(req))
            self._extras.add(task)
            task.add_done_callback(self._extras.discard)

    async def _write(self, session: AsyncSession, req: TranslationRequest, lines: list[TranslationLine]) -> bool:
        """Save the subtitle. Unattended work never replaces a file that isn't ours."""
        foreign = await files.is_foreign(session, req.output_path)
        if req.trigger in UNATTENDED and foreign:
            return False
        text, there = render(req, lines, self.store), Path(req.output_path)
        before = await asyncio.to_thread(there.read_bytes) if await asyncio.to_thread(there.is_file) else None
        part = "until" in (json.loads(req.options_json or "{}").get("watch") or {}) and not foreign  # our own first part of it
        if before is not None and not part and before.replace(b"\r\n", b"\n") != text.encode("utf-8"):  # a person's file, or an earlier translation
            await self._keep(session, req)
        await asyncio.to_thread(atomic_write, req.output_path, text)
        await files.remember(session, req)
        await self._write_dual(session, req, lines)
        return True

    async def _keep(self, session: AsyncSession, req: TranslationRequest) -> None:
        await undo.keep(session, self.store, req.output_path, "replaced", title=req.title, lang=req.target_lang,
                        movie_id=req.movie_id, episode_id=req.episode_id)

    async def _write_dual(self, session: AsyncSession, req: TranslationRequest, lines: list[TranslationLine]) -> bool:
        """The two-language file, when switched on. Someone else's file at that name is never replaced."""
        if not self.store["dual_enabled"]:
            return False
        path = dual_path(req.output_path)
        if await files.is_foreign(session, path):
            return False
        await asyncio.to_thread(atomic_write, path, render_dual(req, lines, self.store))
        await files.remember(session, req, path)
        return True

    async def _add_stats(self, session: AsyncSession, lines: int, chars: int, cost: float, files: int = 1) -> None:
        day = datetime.now().astimezone().strftime("%Y-%m-%d")
        row = await session.get(StatDaily, day)
        if row is None:
            row = StatDaily(date=day, files=0, lines=0, characters=0, cost_usd=0.0)
            session.add(row)
        row.files += files
        row.lines += lines
        row.characters += chars
        row.cost_usd = round(row.cost_usd + cost, 6)

    # ------------------------------------------------------------------ follow-ups
    async def reset_for_retry(
        self, request_id: int, only_flagged: bool = False, people: list[str] | None = None
    ) -> TranslationRequest | None:
        """Translate again: everything, only the lines that failed, or only the lines said by or to ``people``."""
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, request_id)
            if req is None or req.status in ACTIVE:
                return req
            if people:
                await session.execute(
                    update(TranslationLine)
                    .where(
                        TranslationLine.request_id == req.id,
                        TranslationLine.status.not_in(("edited", "passthrough")),
                        or_(TranslationLine.speaker.in_(people), TranslationLine.addressee.in_(people)),
                    )
                    .values(status="pending", flag_reason=None, retry_count=0, reviewed=False)
                )
            elif only_flagged:
                await session.execute(
                    update(TranslationLine)
                    .where(TranslationLine.request_id == req.id, TranslationLine.status == "flagged")
                    .values(status="pending", flag_reason=None)
                )
            else:
                if req.status in ("completed", "needs_review"):  # one that stopped halfway may reuse what was paid for
                    req.options_json = json.dumps({**json.loads(req.options_json or "{}"), "fresh": True})
                await session.execute(delete(TranslationLine).where(TranslationLine.request_id == req.id))
                req.total_lines = req.done_lines = req.flagged_lines = 0
                req.tokens_in = req.tokens_out = 0
                req.cost_usd = 0.0
                req.started_at = None
            req.status, req.error, req.completed_at, req.progress = "pending", None, None, 0
            batch = await session.get(Batch, req.batch_id) if req.batch_id else None
            if batch is not None and batch.status in ("done", "cancelled"):
                req.batch_id = None  # that batch is history, this is a request of its own now
            await session.commit()
            self._publish(req)
        await self.journal.resolve(f"request:{request_id}")
        await self.enqueue(request_id)
        return req

    async def rewrite_all(self) -> tuple[int, int]:
        """Write every finished subtitle again with today's layout and direction marks. (written, left alone)"""
        async with self.sessionmaker() as session:
            q = select(func.max(TranslationRequest.id)).where(TranslationRequest.status.in_(("completed", "needs_review")))
            ids = list((await session.execute(q.group_by(TranslationRequest.output_path))).scalars())
        written = kept = 0
        for rid in ids:
            async with self.sessionmaker() as session:
                req = await session.get(TranslationRequest, rid)
                # deleted or replaced files are left as they are
                if req is None or not await asyncio.to_thread(Path(req.output_path).exists):
                    continue
                done = await self.rewrite_output(session, req)
                written, kept = written + done, kept + (not done)
        return written, kept

    async def fix_direction(
        self, path: str, title: str = "", lang: str | None = None, movie_id: int | None = None, episode_id: int | None = None,
        move: dict | None = None,
    ) -> bool:
        """Write one SubRip file again with today's direction marks, nothing translated. False = it was right already.

        Someone else's file stays someone else's: it is not added to the files TransArr wrote. ``move`` also corrects
        its timing (sync.py). The file as it was is kept, to put back.
        """
        async with self.sessionmaker() as session:
            before = await asyncio.to_thread(Path(path).read_bytes)
            row = await session.get(WrittenFile, path)
            ours = row is not None and not await files.is_foreign(session, path)
            q = select(TranslationRequest).where(TranslationRequest.output_path == path).order_by(TranslationRequest.id.desc())
            req = (await session.execute(q.where(TranslationRequest.status.in_(("completed", "needs_review"))))).scalars().first()
            if ours and req is not None:
                await self.rewrite_output(session, req)
                return await asyncio.to_thread(Path(path).read_bytes) != before
            text = repair_srt(P.decode_subtitle_bytes(before), self.store["rtl_mode"])
            if move:
                text = sync.shift_srt(text, move)
            text = ("\ufeff" if self.store["write_bom"] or before.startswith(b"\xef\xbb\xbf") else "") + text
            if text.encode("utf-8") == before.replace(b"\r\n", b"\n"):
                return False
            old = await asyncio.to_thread(files.file_sha, path)
            await undo.keep(session, self.store, path, "changed", title=title or Path(path).name,
                            lang=lang or self.store["target_languages"][0],
                            movie_id=movie_id, episode_id=episode_id)
            await asyncio.to_thread(atomic_write, path, text)
            new = await asyncio.to_thread(files.file_sha, path) or ""
            if ours and row is not None:
                row.sha = new
            # a person's subtitle we already told the user about is not a new arrival
            await session.execute(
                update(HumanArrival).where(HumanArrival.their_path == path, HumanArrival.their_sha == old).values(their_sha=new)
            )
            await session.commit()
            return True

    async def check_rest(self, session: AsyncSession, req: TranslationRequest) -> int:
        """The user accepts every line still marked, as it is. Lines without a translation stay marked."""
        q = select(TranslationLine).where(TranslationLine.request_id == req.id)
        lines = list((await session.execute(q)).scalars())
        done = [ln for ln in lines if needs_look(ln) and ln.target]
        for ln in done:
            ln.reviewed = True
            if ln.status == "flagged":
                ln.status, ln.flag_reason = "edited", None
        req.flagged_lines = sum(1 for ln in lines if needs_look(ln))  # the text is the same, so the file is too
        req.status = "needs_review" if req.flagged_lines else "completed"
        await session.commit()
        self._publish(req)
        return len(done)

    async def rewrite_output(self, session: AsyncSession, req: TranslationRequest, replace: bool = False) -> bool:
        """Save edited lines to the subtitle file. False = a file that isn't ours is there, and it was left alone."""
        lines = list(
            (
                await session.execute(
                    select(TranslationLine).where(TranslationLine.request_id == req.id).order_by(TranslationLine.position)
                )
            ).scalars()
        )
        req.flagged_lines = sum(1 for ln in lines if needs_look(ln))
        foreign = await files.is_foreign(session, req.output_path)
        ours = replace or not foreign
        if ours:
            if foreign:
                await self._keep(session, req)
            await asyncio.to_thread(atomic_write, req.output_path, render(req, lines, self.store))
            await files.remember(session, req)
            await self._write_dual(session, req, lines)
        if req.status in ("needs_review", "completed"):
            req.status = "needs_review" if req.flagged_lines else "completed"
        await session.commit()
        self._publish(req)
        return ours
