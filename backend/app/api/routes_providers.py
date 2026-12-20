from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import decrypt_secret, encrypt_secret, mask_secret, redact
from ..db import get_session
from ..deps import Services, get_services
from ..models import Provider
from ..schemas import ProviderCreate, ProviderOut, ProviderUpdate, TestResult
from ..services.router import BatchCue, ProviderConfig, ProviderRouter

router = APIRouter(prefix="/api/providers", tags=["providers"])


def to_out(p: Provider) -> ProviderOut:
    out = ProviderOut.model_validate(p)
    plain = decrypt_secret(p.api_key_enc)
    out.has_api_key = bool(plain)
    out.api_key_masked = mask_secret(plain)
    return out


@router.get("", response_model=list[ProviderOut])
async def list_providers(session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(Provider).order_by(Provider.role, Provider.id))).scalars()
    return [to_out(p) for p in rows]


@router.post("", response_model=ProviderOut, status_code=201)
async def create_provider(body: ProviderCreate, session: AsyncSession = Depends(get_session)):
    if body.vendor == "openai_compat" and not body.base_url:
        raise HTTPException(422, "openai_compat requires base_url")
    data = body.model_dump(exclude={"api_key"})
    p = Provider(**data, api_key_enc=encrypt_secret(body.api_key))
    session.add(p)
    await session.commit()
    await session.refresh(p)
    return to_out(p)


@router.get("/{pid}", response_model=ProviderOut)
async def get_provider(pid: int, session: AsyncSession = Depends(get_session)):
    p = await session.get(Provider, pid)
    if not p:
        raise HTTPException(404, "provider not found")
    return to_out(p)


@router.patch("/{pid}", response_model=ProviderOut)
async def update_provider(pid: int, body: ProviderUpdate, session: AsyncSession = Depends(get_session)):
    p = await session.get(Provider, pid)
    if not p:
        raise HTTPException(404, "provider not found")
    data = body.model_dump(exclude_unset=True)
    if "api_key" in data:
        key = data.pop("api_key")
        p.api_key_enc = encrypt_secret(key) if key else None
    for k, v in data.items():
        setattr(p, k, v)
    await session.commit()
    await session.refresh(p)
    return to_out(p)


@router.delete("/{pid}", status_code=204)
async def delete_provider(pid: int, session: AsyncSession = Depends(get_session)):
    p = await session.get(Provider, pid)
    if p:
        await session.delete(p)
        await session.commit()


@router.post("/{pid}/test", response_model=TestResult)
async def test_provider(pid: int, session: AsyncSession = Depends(get_session), svc: Services = Depends(get_services)):
    p = await session.get(Provider, pid)
    if not p:
        raise HTTPException(404, "provider not found")
    cfg = ProviderConfig(
        id=p.id, name=p.name, vendor=p.vendor, model_name=p.model_name, api_key=decrypt_secret(p.api_key_enc),
        base_url=p.base_url, role="primary", max_concurrency=p.max_concurrency, rpm_limit=p.rpm_limit,
    )
    adapter = svc.registry.get(cfg)
    t0 = time.monotonic()
    try:
        out = await ProviderRouter(adapter, primary_retries=0, enable_polish=False).translate_cues(
            [BatchCue(1, "Hello! How are you doing today, my friend?", 3000)]
        )
    except Exception as e:  # noqa: BLE001
        return TestResult(ok=False, message=redact(str(e))[:500])
    o = out[1]
    ms = int((time.monotonic() - t0) * 1000)
    if o.status == "flagged":
        return TestResult(ok=False, message=f"response failed validation: {o.flag_reason}", latency_ms=ms, sample=o.text)
    return TestResult(ok=True, message="ok", latency_ms=ms, sample=o.text)
