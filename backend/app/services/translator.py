"""Translation requests: creation, the per-line pipeline, and the worker queue.

Lifecycle:  pending -> in_progress -> completed | needs_review | failed
            cancel  -> cancelled          restart while running -> resumed automatically

Every cue is a ``TranslationLine``. ``run`` only translates lines whose status is ``pending``, so
resume (after cancel/failure/restart), retry (all lines reset) and "re-translate flagged" (flagged
lines reset) are the same code path. Lines are committed after every batch and streamed to the UI.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import tempfile
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .. import languages
from ..config import decrypt_secret, get_settings, redact
from ..connectors import probe as probe_mod
from ..models import Episode, Service, StatDaily, TranslationCache, TranslationLine, TranslationRequest
from ..settings_store import SettingsStore
from . import parser as P
from .events import bus
from .glossary import GlossaryContext, load_glossary
from .lang_detect import analyze_cues
from .router import PROMPT_VERSION, AdapterRegistry, BatchCue, ProviderConfig, ProviderRouter, Usage
from .rtl_formatter import OutCue, format_text, write_ass, write_srt

log = logging.getLogger(__name__)

ACTIVE = ("pending", "in_progress")
FINISHED = ("completed", "needs_review", "failed", "cancelled")
RETRYABLE_FLAGS = ("service_error", "bad_json")
PostWrite = Callable[[TranslationRequest], Awaitable[None]]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def cache_key(source_text: str, source_lang: str | None, target_lang: str, model: str, glossary_hash: str) -> str:
    raw = "\x1f".join([source_text, source_lang or "", target_lang, model, PROMPT_VERSION, glossary_hash])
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


def output_path_for(store: SettingsStore, spec: RequestSpec) -> str:
    video, _ = probe_mod.split_embedded_ref(spec.source_path)
    video_path = spec.video_path or (video if Path(video).suffix.lower() in P.VIDEO_EXTS else None)
    ext = ".ass" if store["output_format"] == "ass" else ".srt"
    return str(P.derive_output_path(video, spec.target_lang, store["subtitle_tag"] or None, ext, video_path))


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
    )
    session.add(req)
    await session.commit()
    await session.refresh(req)
    bus.publish("request.created", request_summary(req))
    return req, True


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
        "done_lines": r.done_lines,
        "total_lines": r.total_lines,
        "flagged_lines": r.flagged_lines,
        "error": r.error,
        "trigger": r.trigger,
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
            cost_per_1m_in=s.cost_per_1m_in,
            cost_per_1m_out=s.cost_per_1m_out,
        )
        for s in rows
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


def render(req: TranslationRequest, lines: list[TranslationLine], store: SettingsStore) -> str:
    out: list[OutCue] = []
    for ln in sorted(lines, key=lambda x: x.position):
        text = ln.target if ln.target else ln.source
        out.append(
            OutCue(
                ln.start_ms,
                ln.end_ms,
                format_text(text, req.target_lang, store["rtl_marks"], store["max_line_chars"], store["max_lines"]),
                prefix=ln.prefix or "",
                style=ln.style or "Default",
            )
        )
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
        self.queue: asyncio.Queue[int] = asyncio.Queue()
        self._queued: set[int] = set()
        self._running: dict[int, asyncio.Task] = {}
        self._workers: list[asyncio.Task] = []
        self._stopping = False
        self.router_factory: Callable[[list[ProviderConfig], str], ProviderRouter] = self._default_router

    def _default_router(self, configs: list[ProviderConfig], target: str) -> ProviderRouter:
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
        )

    # ------------------------------------------------------------------ queue
    async def enqueue(self, request_id: int) -> None:
        if request_id in self._queued or request_id in self._running:
            return
        self._queued.add(request_id)
        await self.queue.put(request_id)
        await self._publish_active()

    @property
    def depth(self) -> int:
        return self.queue.qsize()

    def is_running(self, request_id: int) -> bool:
        return request_id in self._running

    async def cancel(self, request_id: int) -> bool:
        task = self._running.get(request_id)
        if task is not None:
            task.cancel()
            return True
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, request_id)
            if req is None or req.status not in ACTIVE:
                return False
            req.status, req.completed_at = "cancelled", utcnow()
            await session.commit()
            self._queued.discard(request_id)
            bus.publish("request.progress", request_summary(req))
        await self._publish_active()
        return True

    async def recover(self) -> int:
        """Requests interrupted by a restart continue where they stopped (lines are persisted)."""
        async with self.sessionmaker() as session:
            reqs = list(
                (
                    await session.execute(
                        select(TranslationRequest)
                        .where(TranslationRequest.status.in_(ACTIVE))
                        .order_by(TranslationRequest.id)
                    )
                ).scalars()
            )
            for r in reqs:
                r.status = "pending"
            await session.commit()
        for r in reqs:
            await self.enqueue(r.id)
        return len(reqs)

    async def _worker(self, n: int) -> None:
        while True:
            request_id = await self.queue.get()
            self._queued.discard(request_id)
            task = asyncio.create_task(self.run(request_id))
            self._running[request_id] = task
            try:
                await task
            except asyncio.CancelledError:
                # Shutdown cancels the worker and its request together. Never swallow that: the worker
                # would loop forever, and the request must stay active so the next start resumes it.
                if self._stopping or not task.cancelled():
                    raise
                await self._mark_cancelled(request_id)
            except Exception:  # noqa: BLE001
                log.exception("worker %d crashed on request %s", n, request_id)
            finally:
                self._running.pop(request_id, None)
                self.queue.task_done()
                await self._publish_active()

    def start(self) -> None:
        if not self._workers:
            self._stopping = False
            self._workers = [asyncio.create_task(self._worker(i)) for i in range(self.concurrency)]

    async def stop(self) -> None:
        self._stopping = True
        tasks = [*self._running.values(), *self._workers]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._workers = []

    async def _mark_cancelled(self, request_id: int) -> None:
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, request_id)
            if req is not None and req.status in ACTIVE:
                req.status, req.completed_at = "cancelled", utcnow()
                await session.commit()
                bus.publish("request.progress", request_summary(req))

    async def _publish_active(self) -> None:
        async with self.sessionmaker() as session:
            bus.publish("active.count", {"count": await active_count(session)})

    # ------------------------------------------------------------------ run one request
    async def run(self, request_id: int) -> TranslationRequest | None:
        t0 = time.monotonic()
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, request_id)
            if req is None or req.status in ("cancelled",):
                return req
            try:
                req.status, req.error = "in_progress", None
                req.started_at = req.started_at or utcnow()
                await session.commit()
                bus.publish("request.progress", request_summary(req))

                lines = await self._ensure_lines(session, req)
                if req.status == "failed":
                    return req
                # lines that failed only because a service was down get another chance
                for ln in lines:
                    if ln.status == "flagged" and ln.flag_reason in RETRYABLE_FLAGS:
                        ln.status = "pending"
                await session.commit()

                show_id = None
                if req.episode_id:
                    ep = await session.get(Episode, req.episode_id)
                    show_id = ep.show_id if ep else None
                glossary = await load_glossary(session, req.target_lang, show_id=show_id, movie_id=req.movie_id)
                configs = await load_service_configs(session)
                router = self.router_factory(configs, req.target_lang)
                if router.primary is None:
                    raise RuntimeError("No translation service is configured. Add one under Settings → Services.")
                usage = await self._translate(session, req, lines, router, glossary)
                await self._finish(session, req, lines, usage)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.exception("request %s failed", request_id)
                await session.rollback()
                req = await session.get(TranslationRequest, request_id)
                if req is None:
                    return None
                req.status, req.error, req.completed_at = "failed", redact(str(e))[:2000], utcnow()
                await session.commit()
                bus.publish("request.progress", request_summary(req))
            log.info("request %s %s in %.1fs", request_id, req.status, time.monotonic() - t0)
            return req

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
        with tempfile.TemporaryDirectory(prefix="transarr-") as td:
            parsed = await resolve_source(req.source_path, Path(td))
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
            await session.commit()
            bus.publish("request.progress", request_summary(req))
            return []
        for c in cues:
            lang = report.per_cue.get(c.index)
            needs = P.needs_translation(c.text) and not languages.same_language(lang, req.target_lang)
            session.add(
                TranslationLine(
                    request_id=req.id,
                    position=c.index,
                    start_ms=c.start_ms,
                    end_ms=c.end_ms,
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

    async def _translate(
        self,
        session: AsyncSession,
        req: TranslationRequest,
        lines: list[TranslationLine],
        router: ProviderRouter,
        glossary: GlossaryContext,
    ) -> Usage:
        s = self.store
        usage = Usage()
        model = router.primary.cfg.model_name if router.primary else "none"
        source_lang = req.detected_lang or req.source_lang
        by_pos = {ln.position: ln for ln in lines}
        order = [ln.position for ln in lines]

        def batch_cue(ln: TranslationLine) -> BatchCue:
            done = ln.status in ("ok", "retried", "edited", "passthrough")
            return BatchCue(
                ln.position, ln.source, ln.end_ms - ln.start_ms, ln.detected_lang, ln.is_secondary,
                ln.target if done else None,
            )

        todo: list[TranslationLine] = []
        keys: dict[int, str] = {}
        for ln in lines:
            if ln.status != "pending":
                continue
            k = cache_key(ln.source, ln.detected_lang or source_lang, req.target_lang, model, glossary.hash)
            keys[ln.position] = k
            hit = await session.get(TranslationCache, k)
            if hit is not None and ln.flag_reason is None and ln.retry_count == 0:
                ln.target, ln.status, ln.cache_hit, ln.service_name = hit.translated_text, "ok", True, "cache"
                continue
            todo.append(ln)
        await self._commit_progress(session, req, [ln for ln in lines if ln.cache_hit and ln.status == "ok"])

        size = int(s["batch_size"])
        batches = [todo[i : i + size] for i in range(0, len(todo), size)]
        sem = asyncio.Semaphore(max(1, get_settings().batch_parallelism))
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
                    ctx_before=int(s["context_before"]),
                    ctx_after=int(s["context_after"]),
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
                    ln.flag_reason, ln.warnings = None, o.warnings
                    k = keys.get(pos)
                    if k and o.text:
                        await session.merge(
                            TranslationCache(cache_key=k, target_lang=req.target_lang, model=model, translated_text=o.text)
                        )
                req.tokens_in, req.tokens_out = usage.tokens_in, usage.tokens_out
                await self._commit_progress(session, req, batch)

        await asyncio.gather(*(one(b) for b in batches))
        return usage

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
                    "source": ln.source,
                    "target": ln.target,
                    "status": ln.status,
                    "service_name": ln.service_name,
                    "flag_reason": ln.flag_reason,
                },
            )
        bus.publish("request.progress", request_summary(req))

    async def _finish(
        self, session: AsyncSession, req: TranslationRequest, lines: list[TranslationLine], usage: Usage
    ) -> None:
        req.cost_usd = round((req.cost_usd or 0) + usage.cost_usd, 6)
        translatable = [ln for ln in lines if ln.status != "passthrough"]
        flagged = [ln for ln in translatable if ln.status == "flagged"]
        good = [ln for ln in translatable if ln.status in ("ok", "retried", "edited")]
        req.flagged_lines = len(flagged)
        if translatable and not good:
            reasons = sorted({ln.flag_reason or "unknown" for ln in flagged})
            raise RuntimeError(
                "Nothing could be translated (" + ", ".join(reasons) + "). "
                "Check the translation service under Settings → Services, then press Resume."
            )
        await asyncio.to_thread(atomic_write, req.output_path, render(req, lines, self.store))
        req.status = "needs_review" if flagged else "completed"
        req.completed_at = utcnow()
        req.progress = 100
        await self._add_stats(session, len(good), sum(len(ln.source) for ln in good), usage.cost_usd)
        await session.commit()
        bus.publish("request.progress", request_summary(req))
        for hook in self.post_write:
            try:
                await hook(req)
            except Exception as e:  # noqa: BLE001
                log.warning("post-write hook failed for request %s: %s", req.id, redact(str(e)))

    async def _add_stats(self, session: AsyncSession, lines: int, chars: int, cost: float) -> None:
        day = datetime.now().astimezone().strftime("%Y-%m-%d")
        row = await session.get(StatDaily, day)
        if row is None:
            row = StatDaily(date=day, files=0, lines=0, characters=0, cost_usd=0.0)
            session.add(row)
        row.files += 1
        row.lines += lines
        row.characters += chars
        row.cost_usd = round(row.cost_usd + cost, 6)

    # ------------------------------------------------------------------ follow-ups
    async def reset_for_retry(self, request_id: int, only_flagged: bool = False) -> TranslationRequest | None:
        async with self.sessionmaker() as session:
            req = await session.get(TranslationRequest, request_id)
            if req is None or req.status in ACTIVE:
                return req
            if only_flagged:
                await session.execute(
                    update(TranslationLine)
                    .where(TranslationLine.request_id == req.id, TranslationLine.status == "flagged")
                    .values(status="pending", flag_reason=None)
                )
            else:
                await session.execute(delete(TranslationLine).where(TranslationLine.request_id == req.id))
                req.total_lines = req.done_lines = req.flagged_lines = 0
                req.tokens_in = req.tokens_out = 0
                req.cost_usd = 0.0
                req.started_at = None
            req.status, req.error, req.completed_at, req.progress = "pending", None, None, 0
            await session.commit()
            bus.publish("request.progress", request_summary(req))
        await self.enqueue(request_id)
        return req

    async def rewrite_output(self, session: AsyncSession, req: TranslationRequest) -> None:
        lines = list(
            (
                await session.execute(
                    select(TranslationLine).where(TranslationLine.request_id == req.id).order_by(TranslationLine.position)
                )
            ).scalars()
        )
        req.flagged_lines = sum(1 for ln in lines if ln.status == "flagged")
        await asyncio.to_thread(atomic_write, req.output_path, render(req, lines, self.store))
        if req.status in ("needs_review", "completed"):
            req.status = "needs_review" if req.flagged_lines else "completed"
        await session.commit()
        bus.publish("request.progress", request_summary(req))
