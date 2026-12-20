"""Translation job pipeline + asyncio worker pool.

queued -> parsing -> translating -> validating -> completed | needs_review | failed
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
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..config import decrypt_secret, get_settings, redact
from ..connectors import probe as probe_mod
from ..models import Cue, Job, Provider, TranslationCache
from . import parser as P
from .glossary import GlossaryContext, load_glossary
from .lang_detect import analyze_cues
from .router import PROMPT_VERSION, AdapterRegistry, BatchCue, ProviderConfig, ProviderRouter, Usage
from .rtl_formatter import OutCue, format_text, write_ass_rtl, write_srt

log = logging.getLogger(__name__)

ACTIVE_STATUSES = ("queued", "parsing", "translating", "validating")
PostWriteHook = Callable[[Job], Awaitable[None]]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def cache_key(source_text: str, lang: str | None, model_name: str, prompt_version: str, glossary_hash: str) -> str:
    raw = "\x1f".join([source_text, lang or "", model_name, prompt_version, glossary_hash])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass
class JobOptions:
    sdh_mode: str | None = None


# ============================================================================ job creation
async def create_job(
    session: AsyncSession,
    file_path: str,
    output_profile: str | None = None,
    glossary_id: int | None = None,
    output_path: str | None = None,
    force: bool = False,
) -> tuple[Job, bool]:
    """Create (or return an existing active) job. Returns (job, created)."""
    s = get_settings()
    profile = output_profile or s.default_profile
    video_path, _ = probe_mod.split_embedded_ref(file_path)
    is_video = Path(video_path).suffix.lower() in P.VIDEO_EXTS
    out = output_path or str(P.derive_output_path(file_path, profile, video_path if is_video else None))
    existing = (
        await session.execute(
            select(Job).where(Job.output_path == out, Job.status.in_(ACTIVE_STATUSES)).order_by(Job.id.desc())
        )
    ).scalar_one_or_none()
    if existing and not force:
        return existing, False
    job = Job(file_path=file_path, output_path=out, output_profile=profile, glossary_id=glossary_id, status="queued")
    session.add(job)
    await session.commit()
    await session.refresh(job)
    return job, True


async def load_provider_configs(session: AsyncSession) -> list[ProviderConfig]:
    rows = (await session.execute(select(Provider).where(Provider.is_active.is_(True)).order_by(Provider.id))).scalars()
    return [
        ProviderConfig(
            id=p.id,
            name=p.name,
            vendor=p.vendor,
            model_name=p.model_name,
            api_key=decrypt_secret(p.api_key_enc),
            base_url=p.base_url,
            role=p.role,
            max_concurrency=p.max_concurrency,
            rpm_limit=p.rpm_limit,
            cost_per_1m_in=p.cost_per_1m_in,
            cost_per_1m_out=p.cost_per_1m_out,
        )
        for p in rows
    ]


# ============================================================================ source resolution
async def resolve_source(file_path: str, workdir: Path) -> P.ParsedSubtitle:
    video, stream = probe_mod.split_embedded_ref(file_path)
    p = Path(video)
    if not p.exists():
        raise FileNotFoundError(f"source not found: {video}")
    if p.suffix.lower() in P.SUB_EXTS:
        return P.parse_subtitle_file(p)
    if p.suffix.lower() in P.VIDEO_EXTS:
        if stream is None:
            sidecar = P.pick_source_sidecar(p)
            if sidecar is not None:
                return P.parse_subtitle_file(sidecar)
            pr = await probe_mod.probe(p)
            best = pr.best_text_source()
            if best is None:
                raise ValueError("no text-based source subtitles (sidecar or embedded)")
            stream = best.index
        out = await probe_mod.extract_subtitle(p, stream, workdir / f"stream{stream}.srt")
        return P.parse_subtitle_file(out)
    raise ValueError(f"unsupported source type: {p.suffix}")


# ============================================================================ output
def render_output(job: Job, cues: list[Cue], parsed_meta: dict[int, P.ParsedCue] | None = None, source=None) -> str:  # noqa: ANN001
    s = get_settings()
    out_cues: list[OutCue] = []
    for c in sorted(cues, key=lambda x: x.cue_index):
        text = c.translated_text if c.translated_text else c.source_text
        meta = (parsed_meta or {}).get(c.cue_index)
        out_cues.append(
            OutCue(
                c.start_ms,
                c.end_ms,
                format_text(text, job.output_profile, s.max_line_chars, s.max_lines),
                prefix=meta.prefix if meta else "",
                style=meta.style if meta else "Default",
            )
        )
    if job.output_profile == "ass_rtl":
        return write_ass_rtl(out_cues, source)
    return write_srt(out_cues, bom=s.write_bom)


def atomic_write(path: str | Path, content: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".ivritsub-", suffix=p.suffix, dir=p.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# ============================================================================ pipeline
class TranslationPipeline:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        registry: AdapterRegistry,
        post_write_hooks: list[PostWriteHook] | None = None,
        router_factory: Callable[[list[ProviderConfig]], ProviderRouter] | None = None,
    ):
        self.sessionmaker = sessionmaker
        self.registry = registry
        self.post_write_hooks = post_write_hooks if post_write_hooks is not None else []
        self.router_factory = router_factory or registry.router_for
        # ASS positioning/style metadata per job (kept in memory; SRT output does not need it)
        self._meta: dict[int, tuple[dict[int, P.ParsedCue], object]] = {}

    async def _set_status(self, session: AsyncSession, job: Job, status: str, **fields) -> None:  # noqa: ANN003
        job.status = status
        for k, v in fields.items():
            setattr(job, k, v)
        await session.commit()

    async def run_job(self, job_id: int, opts: JobOptions | None = None) -> Job:
        opts = opts or JobOptions()
        s = get_settings()
        t0 = time.monotonic()
        async with self.sessionmaker() as session:
            job = await session.get(Job, job_id)
            if job is None:
                raise ValueError(f"job {job_id} not found")
            try:
                await self._set_status(session, job, "parsing", error_message=None)
                with tempfile.TemporaryDirectory(prefix="ivritsub-") as td:
                    parsed = await resolve_source(job.file_path, Path(td))
                cues = P.apply_sdh_mode(parsed.cues, opts.sdh_mode or s.sdh_mode)
                if not cues:
                    raise ValueError("source subtitle has no usable cues")
                # re-number densely so ids are stable 1..N for this job
                for i, c in enumerate(cues, start=1):
                    c.index = i
                self._meta[job.id] = ({c.index: c for c in cues}, parsed.source)

                report = await asyncio.to_thread(analyze_cues, cues)
                job.detected_primary_lang = report.primary
                job.detected_secondary_langs_json = json.dumps(report.secondary)
                if report.primary == "he":
                    await self._set_status(
                        session, job, "needs_review", error_message="source subtitle is already Hebrew",
                        completed_at=utcnow(),
                    )
                    return job

                await session.execute(delete(Cue).where(Cue.job_id == job.id))
                rows = [
                    Cue(
                        job_id=job.id,
                        cue_index=c.index,
                        start_ms=c.start_ms,
                        end_ms=c.end_ms,
                        source_text=c.text,
                        detected_lang=report.per_cue.get(c.index),
                        is_secondary_lang=c.index in report.secondary_cues,
                        is_sdh=c.is_sdh,
                        status="pending",
                    )
                    for c in cues
                ]
                session.add_all(rows)
                job.total_cues = len(rows)
                await self._set_status(session, job, "translating")

                glossary = await load_glossary(session, job.glossary_id)
                configs = await load_provider_configs(session)
                router = self.router_factory(configs)
                if router.primary is None:
                    raise RuntimeError("no active primary provider configured")
                job.provider_id = router.primary.cfg.id
                usage = await self._translate_rows(session, rows, router, glossary, report.primary)

                await self._set_status(session, job, "validating")
                await self._finish(session, job, rows, usage, t0)
            except Exception as e:  # noqa: BLE001
                log.exception("job %s failed", job_id)
                await session.rollback()
                job = await session.get(Job, job_id)
                assert job is not None
                job.status = "failed"
                job.error_message = redact(str(e))[:2000]
                job.completed_at = utcnow()
                job.duration_ms = int((time.monotonic() - t0) * 1000)
                await session.commit()
            return job

    async def _translate_rows(
        self,
        session: AsyncSession,
        rows: list[Cue],
        router: ProviderRouter,
        glossary: GlossaryContext,
        primary_lang: str | None,
        only: set[int] | None = None,
    ) -> Usage:
        s = get_settings()
        model = router.primary.cfg.model_name if router.primary else "none"
        usage = Usage()
        lookup = {
            r.cue_index: BatchCue(r.cue_index, r.source_text, r.end_ms - r.start_ms, r.detected_lang, r.is_secondary_lang)
            for r in rows
        }
        order = [r.cue_index for r in rows]
        by_idx = {r.cue_index: r for r in rows}
        todo: list[Cue] = []
        keys: dict[int, str] = {}
        for r in rows:
            if only is not None and r.cue_index not in only:
                continue
            if not P.needs_translation(r.source_text) or r.detected_lang == "he":
                r.translated_text, r.status, r.flag_reason = r.source_text, "ok", None
                continue
            k = cache_key(r.source_text, r.detected_lang, model, PROMPT_VERSION, glossary.hash)
            keys[r.cue_index] = k
            if only is None:
                hit = await session.get(TranslationCache, k)
                if hit is not None:
                    r.translated_text, r.cache_hit, r.status = hit.translated_text, True, "ok"
                    continue
            todo.append(r)
        await session.commit()

        size = s.effective_batch_size
        batches = [todo[i : i + size] for i in range(0, len(todo), size)]

        async def one(batch: list[Cue]):
            return await router.translate_cues(
                [lookup[r.cue_index] for r in batch],
                context_lookup=lookup,
                all_ids=order,
                source_lang=primary_lang,
                glossary=glossary,
                usage=usage,
                ctx_before=s.context_before,
                ctx_after=s.context_after,
            )

        results = await asyncio.gather(*(one(b) for b in batches))
        for outcomes in results:
            for cid, o in outcomes.items():
                r = by_idx[cid]
                r.retry_count = (r.retry_count or 0) + o.retry_count
                if o.status == "flagged":
                    r.status = "flagged"
                    r.flag_reason = o.flag_reason
                    if o.text:
                        r.translated_text = o.text
                    continue
                # a cue that needed earlier attempts (incl. a previous flagged run) is "retried"
                r.translated_text = o.text
                r.status = "retried" if r.retry_count > 0 else o.status
                r.flag_reason = o.warnings  # soft warnings only
                k = keys.get(cid)
                if k:
                    await session.merge(
                        TranslationCache(
                            cache_key=k,
                            source_lang=r.detected_lang,
                            model_name=model,
                            prompt_version=PROMPT_VERSION,
                            glossary_hash=glossary.hash,
                            translated_text=o.text,
                        )
                    )
        await session.commit()
        return usage

    async def _finish(self, session: AsyncSession, job: Job, rows: list[Cue], usage: Usage, t0: float) -> None:
        job.tokens_in = (job.tokens_in or 0) + usage.tokens_in
        job.tokens_out = (job.tokens_out or 0) + usage.tokens_out
        job.estimated_cost_usd = round((job.estimated_cost_usd or 0) + usage.cost_usd, 6)
        job.flagged_cues = sum(1 for r in rows if r.status == "flagged")
        job.translated_cues = sum(1 for r in rows if r.status in ("ok", "retried"))
        meta, source = self._meta.get(job.id, ({}, None))
        content = render_output(job, rows, meta, source)
        await asyncio.to_thread(atomic_write, job.output_path, content)
        job.status = "needs_review" if job.flagged_cues else "completed"
        job.completed_at = utcnow()
        job.duration_ms = int((time.monotonic() - t0) * 1000)
        await session.commit()
        for hook in self.post_write_hooks:
            try:
                await hook(job)
            except Exception as e:  # noqa: BLE001
                log.warning("post-write hook failed for job %s: %s", job.id, redact(str(e)))

    # ------------------------------------------------------------------ follow-ups
    async def retranslate_flagged(self, job_id: int) -> Job:
        t0 = time.monotonic()
        async with self.sessionmaker() as session:
            job = await session.get(Job, job_id)
            if job is None:
                raise ValueError("job not found")
            rows = list((await session.execute(select(Cue).where(Cue.job_id == job_id).order_by(Cue.cue_index))).scalars())
            flagged = {r.cue_index for r in rows if r.status == "flagged"}
            if not flagged:
                return job
            await self._set_status(session, job, "translating")
            try:
                glossary = await load_glossary(session, job.glossary_id)
                router = self.router_factory(await load_provider_configs(session))
                usage = await self._translate_rows(session, rows, router, glossary, job.detected_primary_lang, only=flagged)
                await self._finish(session, job, rows, usage, t0)
            except Exception as e:  # noqa: BLE001
                job.status, job.error_message = "failed", redact(str(e))[:2000]
                await session.commit()
            return job

    async def rewrite_output(self, session: AsyncSession, job: Job) -> None:
        rows = list((await session.execute(select(Cue).where(Cue.job_id == job.id).order_by(Cue.cue_index))).scalars())
        job.flagged_cues = sum(1 for r in rows if r.status == "flagged")
        job.translated_cues = sum(1 for r in rows if r.status in ("ok", "retried"))
        meta, source = self._meta.get(job.id, ({}, None))
        await asyncio.to_thread(atomic_write, job.output_path, render_output(job, rows, meta, source))
        if job.status in ("needs_review", "completed"):
            job.status = "needs_review" if job.flagged_cues else "completed"
        await session.commit()


# ============================================================================ queue
class JobQueue:
    def __init__(self, pipeline: TranslationPipeline, concurrency: int | None = None):
        self.pipeline = pipeline
        self.concurrency = concurrency or get_settings().worker_concurrency
        self.queue: asyncio.Queue[tuple[int, JobOptions]] = asyncio.Queue()
        self._tasks: list[asyncio.Task] = []
        self._queued: set[int] = set()

    @property
    def depth(self) -> int:
        return self.queue.qsize()

    async def enqueue(self, job_id: int, opts: JobOptions | None = None) -> None:
        if job_id in self._queued:
            return
        self._queued.add(job_id)
        await self.queue.put((job_id, opts or JobOptions()))

    async def recover(self) -> int:
        """Re-queue jobs interrupted by a restart."""
        async with self.pipeline.sessionmaker() as session:
            jobs = list(
                (await session.execute(select(Job).where(Job.status.in_(ACTIVE_STATUSES)).order_by(Job.id))).scalars()
            )
            for j in jobs:
                j.status = "queued"
            await session.commit()
        for j in jobs:
            await self.enqueue(j.id)
        return len(jobs)

    async def _worker(self, n: int) -> None:
        while True:
            job_id, opts = await self.queue.get()
            try:
                await self.pipeline.run_job(job_id, opts)
            except Exception:  # noqa: BLE001
                log.exception("worker %d crashed on job %s", n, job_id)
            finally:
                self._queued.discard(job_id)
                self.queue.task_done()

    def start(self) -> None:
        if not self._tasks:
            self._tasks = [asyncio.create_task(self._worker(i)) for i in range(self.concurrency)]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
