"""*arr eligibility gating.

decide() is pure and applies the rules in a fixed order (first match wins):
  1. valid .he.srt/.heb.srt sidecar            -> SKIP  ALREADY_EXISTS_HE_SRT
     (an existing but invalid Hebrew sidecar     -> NEEDS_REVIEW INVALID_HE_SIDECAR, never overwritten)
  2. embedded Hebrew sub & !allow_embedded_he  -> SKIP  EMBEDDED_HEBREW_PRESENT
  3. require_bazarr_wanted & not wanted        -> SKIP  NOT_WANTED_IN_BAZARR
                                 (Bazarr down) -> NEEDS_REVIEW BAZARR_UNAVAILABLE
  4. file missing / unmonitored                -> SKIP  UNMONITORED_OR_MISSING
  5. no usable text source subs                -> SKIP  NO_SOURCE_SUBS
                                (probe failed) -> NEEDS_REVIEW PROBE_ERROR
  6. otherwise                                 -> TRANSLATE (deduplicated by EligibilityService)
force_override skips rules 1-3 and monitoring, but a missing file / missing source still skips.
"""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import decrypt_secret, redact
from ..connectors import probe as probe_mod
from ..connectors.base import ArrError, PathMapper
from ..connectors.bazarr import BazarrClient, BazarrWanted
from ..connectors.radarr import ArrMediaItem, RadarrClient
from ..connectors.sonarr import SonarrClient
from ..models import ArrInstance, MediaEligibility, SyncRun
from . import parser as P

log = logging.getLogger(__name__)

TRANSLATE, SKIP, NEEDS_REVIEW = "translate", "skip", "needs_review"


@dataclass
class MediaFacts:
    file_exists: bool
    monitored: bool
    valid_he_sidecar: bool = False
    invalid_he_sidecar: bool = False
    embedded_he: bool = False
    bazarr_checked: bool = False  # a Bazarr instance answered
    bazarr_error: bool = False
    bazarr_wanted_he: bool = False
    source_sub_path: str | None = None
    probe_error: str | None = None
    audio_langs: list[str] = field(default_factory=list)


@dataclass
class InstanceFlags:
    respect_monitored: bool = True
    require_bazarr_wanted: bool = False
    allow_embedded_he: bool = False


@dataclass
class Decision:
    decision: str
    reason_code: str


def decide(f: MediaFacts, flags: InstanceFlags, force_override: bool = False) -> Decision:
    if not force_override:
        # 1
        if f.valid_he_sidecar:
            return Decision(SKIP, "ALREADY_EXISTS_HE_SRT")
        if f.invalid_he_sidecar:
            return Decision(NEEDS_REVIEW, "INVALID_HE_SIDECAR")
        # 2
        if f.embedded_he and not flags.allow_embedded_he:
            return Decision(SKIP, "EMBEDDED_HEBREW_PRESENT")
        # 3
        if flags.require_bazarr_wanted:
            if f.bazarr_error:
                return Decision(NEEDS_REVIEW, "BAZARR_UNAVAILABLE")
            if not (f.bazarr_checked and f.bazarr_wanted_he):
                return Decision(SKIP, "NOT_WANTED_IN_BAZARR")
    # 4
    if not f.file_exists or (flags.respect_monitored and not f.monitored and not force_override):
        return Decision(SKIP, "UNMONITORED_OR_MISSING")
    # 5
    if not f.source_sub_path:
        if f.probe_error:
            return Decision(NEEDS_REVIEW, "PROBE_ERROR")
        return Decision(SKIP, "NO_SOURCE_SUBS")
    # 6
    return Decision(TRANSLATE, "FORCED_OVERRIDE" if force_override else "ELIGIBLE")


# ============================================================================ fact gathering
async def gather_facts(item: ArrMediaItem, local_path: str | None, wanted: BazarrWanted | None, bazarr_error: bool) -> MediaFacts:
    exists = bool(local_path) and item.has_file and Path(local_path).is_file()
    f = MediaFacts(file_exists=exists, monitored=item.monitored, audio_langs=list(item.audio_langs))
    if wanted is not None:
        f.bazarr_checked = True
        f.bazarr_wanted_he = item.arr_item_id in (wanted.movies if item.media_type == "movie" else wanted.episodes)
    f.bazarr_error = bazarr_error
    if not exists:
        f.embedded_he = "he" in item.embedded_sub_langs
        return f
    vp = Path(local_path)  # type: ignore[arg-type]
    for sub in await asyncio.to_thread(P.find_sidecar_subs, vp):
        if P.sidecar_lang(sub, vp.stem) == "he":
            if await asyncio.to_thread(P.is_valid_hebrew_sub, sub):
                f.valid_he_sidecar = True
                break
            f.invalid_he_sidecar = True
    if f.valid_he_sidecar:
        f.invalid_he_sidecar = False
    side = await asyncio.to_thread(P.pick_source_sidecar, vp)
    pr = await probe_mod.probe(vp)
    if pr.error:
        f.probe_error = pr.error
        f.embedded_he = "he" in item.embedded_sub_langs
    else:
        f.embedded_he = pr.has_embedded_hebrew or "he" in item.embedded_sub_langs
        for a in pr.audio_langs:
            if a not in f.audio_langs:
                f.audio_langs.append(a)
    if side is not None:
        f.source_sub_path = str(side)
    elif not pr.error:
        best = pr.best_text_source()
        if best is not None:
            f.source_sub_path = f"{vp}{probe_mod.EMBEDDED_SEP}{best.index}"
    return f


# ============================================================================ service
def client_for(inst: ArrInstance, http=None):  # noqa: ANN001
    key = decrypt_secret(inst.api_key_enc)
    cls = {"radarr": RadarrClient, "sonarr": SonarrClient, "bazarr": BazarrClient}[inst.kind]
    return cls(inst.base_url, key, client=http)


class EligibilityService:
    def __init__(self, sessionmaker, create_and_enqueue=None, http=None, probe_concurrency: int = 4):  # noqa: ANN001
        """create_and_enqueue(session, source_path, glossary_external_id) -> job_id | None"""
        self.sessionmaker = sessionmaker
        self.create_and_enqueue = create_and_enqueue
        self.http = http
        self._locks: dict[int, asyncio.Lock] = {}
        self._probe_sem = asyncio.Semaphore(probe_concurrency)

    def lock_for(self, instance_id: int) -> asyncio.Lock:
        return self._locks.setdefault(instance_id, asyncio.Lock())

    async def _bazarr_wanted(self, session: AsyncSession) -> tuple[BazarrWanted | None, bool]:
        inst = (
            await session.execute(select(ArrInstance).where(ArrInstance.kind == "bazarr", ArrInstance.enabled.is_(True)))
        ).scalars().first()
        if inst is None:
            return None, False
        client = client_for(inst, self.http)
        try:
            return await client.wanted(), False
        except (ArrError, Exception) as e:  # noqa: BLE001
            log.warning("bazarr wanted lookup failed: %s", redact(str(e)))
            return None, True
        finally:
            await client.aclose()

    async def sync_instance(
        self,
        instance_id: int,
        trigger: str = "manual",
        dry_run: bool = False,
        only_item_ids: set[int] | None = None,
    ) -> SyncRun:
        async with self.lock_for(instance_id), self.sessionmaker() as session:
            inst = await session.get(ArrInstance, instance_id)
            if inst is None:
                raise ValueError("instance not found")
            run = SyncRun(trigger=trigger, dry_run=dry_run)
            session.add(run)
            await session.commit()
            summary: dict = {"instance": inst.name, "kind": inst.kind, "reasons": {}, "errors": [], "items": []}
            if inst.kind == "bazarr":
                summary["note"] = "Bazarr is auxiliary (wanted lookups and disk scans); sync Radarr/Sonarr instead."
                return await self._close_run(session, run, summary)
            mapper = PathMapper(inst.path_from, inst.path_to)
            flags = InstanceFlags(inst.respect_monitored, inst.require_bazarr_wanted, inst.allow_embedded_he)
            client = client_for(inst, self.http)
            try:
                if inst.kind == "radarr":
                    if only_item_ids:
                        items = [await client.movie(i) for i in only_item_ids]
                    else:
                        items = await client.movies()
                else:
                    items = await client.all_episodes(only_item_ids)
                wanted, bz_err = (None, False)
                if inst.require_bazarr_wanted:
                    wanted, bz_err = await self._bazarr_wanted(session)
                    if wanted is None and not bz_err:
                        summary["errors"].append("require_bazarr_wanted is on but no Bazarr instance is configured")

                async def facts_for(it: ArrMediaItem):
                    async with self._probe_sem:
                        local = mapper.map(it.file_path)
                        return it, local, await gather_facts(it, local, wanted, bz_err)

                gathered = await asyncio.gather(*(facts_for(it) for it in items), return_exceptions=True)
                for g in gathered:
                    if isinstance(g, BaseException):
                        run.error_count += 1
                        summary["errors"].append(redact(str(g))[:300])
                        continue
                    it, local, facts = g
                    await self._apply(session, inst, run, summary, it, local, facts, flags, dry_run)
                inst.last_synced_at = datetime.now(timezone.utc)
                inst.last_error = None
            except Exception as e:  # noqa: BLE001
                run.error_count += 1
                inst.last_error = redact(str(e))[:1000]
                summary["errors"].append(inst.last_error)
                log.warning("sync of %s failed: %s", inst.name, inst.last_error)
            finally:
                await client.aclose()
            return await self._close_run(session, run, summary)

    async def _apply(self, session, inst, run, summary, it: ArrMediaItem, local, facts: MediaFacts, flags, dry_run):  # noqa: ANN001
        row = (
            await session.execute(
                select(MediaEligibility).where(
                    MediaEligibility.arr_instance_id == inst.id,
                    MediaEligibility.media_type == it.media_type,
                    MediaEligibility.arr_item_id == it.arr_item_id,
                )
            )
        ).scalar_one_or_none()
        force = bool(row and row.force_override)
        d = decide(facts, flags, force)
        run.items_checked += 1
        summary["reasons"][d.reason_code] = summary["reasons"].get(d.reason_code, 0) + 1
        target = str(P.derive_output_path(local, "rtl_marks")) if local else None
        if row is None:
            row = MediaEligibility(arr_instance_id=inst.id, media_type=it.media_type, arr_item_id=it.arr_item_id,
                                   title=it.title, decision=d.decision, reason_code=d.reason_code)
            if not dry_run:
                session.add(row)
        if dry_run:
            if len(summary["items"]) < 500:
                summary["items"].append({"title": it.title, "decision": d.decision, "reason": d.reason_code,
                                         "file": local, "source": facts.source_sub_path})
            run.queued_count += d.decision == TRANSLATE
            run.skipped_count += d.decision != TRANSLATE
            return
        row.title = it.title
        row.external_id = it.external_id
        row.file_path = local
        row.target_he_path = target
        row.source_sub_path = facts.source_sub_path
        row.audio_langs_json = json.dumps(facts.audio_langs)
        row.embedded_he_subs = facts.embedded_he
        row.bazarr_missing_he = facts.bazarr_wanted_he
        row.decision, row.reason_code = d.decision, d.reason_code
        row.evaluated_at = datetime.now(timezone.utc)
        if d.decision == TRANSLATE and self.create_and_enqueue and facts.source_sub_path:
            job_id = await self.create_and_enqueue(session, facts.source_sub_path, it.external_id, local)
            if job_id is not None:
                row.job_id = job_id
                run.queued_count += 1
        else:
            run.skipped_count += 1
        await session.commit()

    async def _close_run(self, session: AsyncSession, run: SyncRun, summary: dict) -> SyncRun:
        run.finished_at = datetime.now(timezone.utc)
        run.summary_json = json.dumps(summary, ensure_ascii=False, default=str)
        await session.commit()
        await session.refresh(run)
        return run

    async def post_write_scan(self, job) -> None:  # noqa: ANN001
        """After a subtitle is written, ask Bazarr to rescan that movie/series."""
        async with self.sessionmaker() as session:
            row = (
                await session.execute(select(MediaEligibility).where(MediaEligibility.job_id == job.id))
            ).scalars().first()
            if row is None:
                return
            bz = (
                await session.execute(select(ArrInstance).where(ArrInstance.kind == "bazarr", ArrInstance.enabled.is_(True)))
            ).scalars().first()
            if bz is None:
                return
            owner = await session.get(ArrInstance, row.arr_instance_id)
        client = client_for(bz, self.http)
        try:
            if row.media_type == "movie":
                await client.scan_movie(row.arr_item_id)
            elif owner is not None:
                sc = client_for(owner, self.http)
                try:
                    ep = await sc.episode(row.arr_item_id)
                finally:
                    await sc.aclose()
                await client.scan_series(int(ep["seriesId"]))
        finally:
            await client.aclose()


def facts_debug(f: MediaFacts) -> dict:
    return asdict(f)
