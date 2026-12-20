from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import decrypt_secret, encrypt_secret, mask_secret, redact
from ..db import get_session
from ..deps import Services, get_services, make_enqueue
from ..models import ArrInstance, MediaEligibility, SyncRun
from ..schemas import ArrCreate, ArrOut, ArrUpdate, EligibilityOut, EligibilityOverride, SyncRunOut, TestResult
from ..services.eligibility import client_for

router = APIRouter(tags=["arr"])


def to_out(a: ArrInstance) -> ArrOut:
    out = ArrOut.model_validate(a)
    plain = decrypt_secret(a.api_key_enc)
    out.has_api_key, out.api_key_masked = bool(plain), mask_secret(plain)
    out.last_error = redact(a.last_error) if a.last_error else None
    return out


@router.get("/api/arr", response_model=list[ArrOut])
async def list_arr(session: AsyncSession = Depends(get_session)):
    return [to_out(a) for a in (await session.execute(select(ArrInstance).order_by(ArrInstance.id))).scalars()]


@router.post("/api/arr", response_model=ArrOut, status_code=201)
async def create_arr(body: ArrCreate, session: AsyncSession = Depends(get_session)):
    a = ArrInstance(**body.model_dump(exclude={"api_key"}), api_key_enc=encrypt_secret(body.api_key))
    session.add(a)
    await session.commit()
    await session.refresh(a)
    return to_out(a)


@router.patch("/api/arr/{aid}", response_model=ArrOut)
async def update_arr(aid: int, body: ArrUpdate, session: AsyncSession = Depends(get_session)):
    a = await session.get(ArrInstance, aid)
    if not a:
        raise HTTPException(404, "instance not found")
    data = body.model_dump(exclude_unset=True)
    if "api_key" in data:
        key = data.pop("api_key")
        a.api_key_enc = encrypt_secret(key) if key else None
    for k, v in data.items():
        setattr(a, k, v)
    await session.commit()
    await session.refresh(a)
    return to_out(a)


@router.delete("/api/arr/{aid}", status_code=204)
async def delete_arr(aid: int, session: AsyncSession = Depends(get_session)):
    a = await session.get(ArrInstance, aid)
    if a:
        await session.delete(a)
        await session.commit()


@router.post("/api/arr/{aid}/test", response_model=TestResult)
async def test_arr(aid: int, session: AsyncSession = Depends(get_session), svc: Services = Depends(get_services)):
    a = await session.get(ArrInstance, aid)
    if not a:
        raise HTTPException(404, "instance not found")
    client = client_for(a, svc.http)
    t0 = time.monotonic()
    try:
        st = await client.system_status()
        version = (st or {}).get("version") or (st or {}).get("data", {}).get("bazarr_version", "?")
        return TestResult(ok=True, message=f"{a.kind} {version}", latency_ms=int((time.monotonic() - t0) * 1000))
    except Exception as e:  # noqa: BLE001
        return TestResult(ok=False, message=redact(str(e))[:500])
    finally:
        await client.aclose()


@router.post("/api/arr/{aid}/sync", response_model=SyncRunOut)
async def sync_arr(aid: int, dry_run: bool = Query(True), svc: Services = Depends(get_services)):
    """Dry run by default: evaluates every item and reports decisions without writing rows or queuing jobs."""
    try:
        return await svc.eligibility.sync_instance(aid, trigger="manual", dry_run=dry_run)
    except ValueError as e:
        raise HTTPException(404, str(e)) from None


@router.post("/api/arr/sync", response_model=list[SyncRunOut])
async def sync_all(dry_run: bool = Query(True), session: AsyncSession = Depends(get_session), svc: Services = Depends(get_services)):
    ids = list(
        (await session.execute(select(ArrInstance.id).where(ArrInstance.enabled.is_(True), ArrInstance.kind != "bazarr"))).scalars()
    )
    return [await svc.eligibility.sync_instance(i, trigger="manual", dry_run=dry_run) for i in ids]


@router.get("/api/arr/sync-runs", response_model=list[SyncRunOut])
async def sync_runs(limit: int = Query(20, le=200), session: AsyncSession = Depends(get_session)):
    return list((await session.execute(select(SyncRun).order_by(SyncRun.id.desc()).limit(limit))).scalars())


# ------------------------------------------------------------------ eligibility
@router.get("/api/eligibility", response_model=dict)
async def list_eligibility(
    decision: str | None = None,
    reason: str | None = None,
    instance_id: int | None = None,
    q: str | None = None,
    limit: int = Query(100, le=1000),
    offset: int = 0,
    session: AsyncSession = Depends(get_session),
):
    stmt = select(MediaEligibility)
    if decision:
        stmt = stmt.where(MediaEligibility.decision == decision)
    if reason:
        stmt = stmt.where(MediaEligibility.reason_code == reason)
    if instance_id:
        stmt = stmt.where(MediaEligibility.arr_instance_id == instance_id)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(MediaEligibility.title.ilike(like), MediaEligibility.file_path.ilike(like)))
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    rows = (await session.execute(stmt.order_by(MediaEligibility.title).limit(limit).offset(offset))).scalars()
    counts = dict(
        (await session.execute(select(MediaEligibility.decision, func.count()).group_by(MediaEligibility.decision))).all()
    )
    return {"total": total, "counts": counts, "items": [EligibilityOut.model_validate(r).model_dump(mode="json") for r in rows]}


@router.patch("/api/eligibility/{eid}", response_model=EligibilityOut)
async def override_eligibility(
    eid: int, body: EligibilityOverride, session: AsyncSession = Depends(get_session), svc: Services = Depends(get_services)
):
    row = await session.get(MediaEligibility, eid)
    if not row:
        raise HTTPException(404, "not found")
    row.force_override = body.force_override
    await session.commit()
    # targeted re-evaluation so the decision reflects the override immediately
    await svc.eligibility.sync_instance(row.arr_instance_id, trigger="manual", only_item_ids={row.arr_item_id})
    await session.refresh(row)
    return row


@router.post("/api/eligibility/{eid}/queue", response_model=EligibilityOut)
async def queue_eligibility(eid: int, session: AsyncSession = Depends(get_session), svc: Services = Depends(get_services)):
    row = await session.get(MediaEligibility, eid)
    if not row:
        raise HTTPException(404, "not found")
    if not row.source_sub_path:
        raise HTTPException(409, "no source subtitle for this item")
    row.job_id = await make_enqueue(svc.queue)(session, row.source_sub_path, row.external_id, row.file_path)
    await session.commit()
    await session.refresh(row)
    return row
