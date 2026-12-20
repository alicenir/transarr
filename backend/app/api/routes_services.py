"""Translation services: an ordered cascade (primary first, then fallbacks)."""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import decrypt_secret, encrypt_secret, mask_secret, redact
from ..deps import Authed, Services, get_db, get_services
from ..models import Service
from ..services.router import ADAPTERS, BatchCue, ProviderConfig, ProviderError

router = APIRouter(prefix="/api/services", tags=["services"], dependencies=[Authed])

PROVIDERS = [
    {"id": "openai", "name": "OpenAI", "needs_key": True, "default_model": "gpt-4.1-mini",
     "models": ["gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini", "gpt-4o"]},
    {"id": "anthropic", "name": "Anthropic", "needs_key": True, "default_model": "claude-haiku-5-5",
     "models": ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"]},
    {"id": "gemini", "name": "Google Gemini", "needs_key": True, "default_model": "gemini-2.5-flash",
     "models": ["gemini-2.5-flash", "gemini-2.5-pro"]},
    {"id": "deepseek", "name": "DeepSeek", "needs_key": True, "default_model": "deepseek-chat", "models": ["deepseek-chat"]},
    {"id": "mistral", "name": "Mistral", "needs_key": True, "default_model": "mistral-large-latest",
     "models": ["mistral-large-latest", "mistral-small-latest"]},
    {"id": "xai", "name": "xAI Grok", "needs_key": True, "default_model": "grok-3-mini", "models": ["grok-3-mini", "grok-3"]},
    {"id": "openai_compat", "name": "OpenAI-compatible (Ollama, LM Studio, OpenRouter…)", "needs_key": False,
     "needs_base_url": True, "default_model": "", "models": []},
]


class ServiceIn(BaseModel):
    provider: str
    name: str = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=200)
    base_url: str | None = None
    api_key: str | None = None  # omitted / null on update = keep
    enabled: bool = True
    max_concurrency: int = Field(2, ge=1, le=20)
    rpm_limit: int = Field(60, ge=0, le=10000)
    cost_per_1m_in: float = Field(0.0, ge=0)
    cost_per_1m_out: float = Field(0.0, ge=0)


class Reorder(BaseModel):
    ids: list[int]


def view(s: Service) -> dict:
    key = decrypt_secret(s.api_key_enc)
    return {
        "id": s.id,
        "provider": s.provider,
        "name": s.name,
        "position": s.position,
        "enabled": s.enabled,
        "model": s.model,
        "base_url": s.base_url,
        "has_api_key": bool(key),
        "api_key_masked": mask_secret(key),
        "max_concurrency": s.max_concurrency,
        "rpm_limit": s.rpm_limit,
        "cost_per_1m_in": s.cost_per_1m_in,
        "cost_per_1m_out": s.cost_per_1m_out,
    }


def _check(body: ServiceIn) -> None:
    if body.provider not in ADAPTERS:
        raise HTTPException(422, f"unknown provider {body.provider!r}")
    if body.provider == "openai_compat" and not body.base_url:
        raise HTTPException(422, "base URL is required for OpenAI-compatible services")
    if body.base_url and not body.base_url.startswith(("http://", "https://")):
        raise HTTPException(422, "base URL must start with http:// or https://")


@router.get("/providers")
async def providers():
    return PROVIDERS


@router.get("")
async def list_services(session: AsyncSession = Depends(get_db)):
    rows = (await session.execute(select(Service).order_by(Service.position, Service.id))).scalars()
    return [view(s) for s in rows]


@router.post("")
async def create_service(body: ServiceIn, session: AsyncSession = Depends(get_db)):
    _check(body)
    pos = (await session.execute(select(func.coalesce(func.max(Service.position), -1)))).scalar() + 1
    s = Service(
        provider=body.provider, name=body.name.strip(), model=body.model.strip(), base_url=body.base_url or None,
        api_key_enc=encrypt_secret(body.api_key) if body.api_key else None, enabled=body.enabled, position=pos,
        max_concurrency=body.max_concurrency, rpm_limit=body.rpm_limit,
        cost_per_1m_in=body.cost_per_1m_in, cost_per_1m_out=body.cost_per_1m_out,
    )
    session.add(s)
    await session.commit()
    return view(s)


@router.put("/{service_id}")
async def update_service(service_id: int, body: ServiceIn, session: AsyncSession = Depends(get_db)):
    _check(body)
    s = await session.get(Service, service_id)
    if s is None:
        raise HTTPException(404, "service not found")
    s.provider, s.name, s.model = body.provider, body.name.strip(), body.model.strip()
    s.base_url, s.enabled = body.base_url or None, body.enabled
    s.max_concurrency, s.rpm_limit = body.max_concurrency, body.rpm_limit
    s.cost_per_1m_in, s.cost_per_1m_out = body.cost_per_1m_in, body.cost_per_1m_out
    if body.api_key is not None:
        s.api_key_enc = encrypt_secret(body.api_key) if body.api_key else None
    await session.commit()
    return view(s)


@router.delete("/{service_id}")
async def delete_service(service_id: int, session: AsyncSession = Depends(get_db)):
    s = await session.get(Service, service_id)
    if s is not None:
        await session.delete(s)
        await session.commit()
    return {"ok": True}


@router.post("/reorder")
async def reorder(body: Reorder, session: AsyncSession = Depends(get_db)):
    rows = {s.id: s for s in (await session.execute(select(Service))).scalars()}
    for pos, sid in enumerate(body.ids):
        if sid in rows:
            rows[sid].position = pos
    await session.commit()
    return {"ok": True}


@router.post("/{service_id}/test")
async def test_service(service_id: int, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """Translate two sample lines into the first target language."""
    s = await session.get(Service, service_id)
    if s is None:
        raise HTTPException(404, "service not found")
    cfg = ProviderConfig(
        id=s.id, name=s.name, vendor=s.provider, model_name=s.model, api_key=decrypt_secret(s.api_key_enc),
        base_url=s.base_url, max_concurrency=s.max_concurrency, rpm_limit=s.rpm_limit,
    )
    target = services.store["target_languages"][0]
    router_ = services.registry.router_for([cfg], target, primary_retries=0, fallback_retries=0)
    cues = [BatchCue(1, "Where were you last night?", 2000), BatchCue(2, "I told you, I was at work.", 2000)]
    t0 = time.monotonic()
    try:
        out = await router_.translate_cues(cues)
    except ProviderError as e:
        return {"ok": False, "error": redact(str(e))}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": redact(f"{type(e).__name__}: {e}")}
    ms = int((time.monotonic() - t0) * 1000)
    lines = [{"source": c.text, "target": out[c.id].text, "status": out[c.id].status, "reason": out[c.id].flag_reason} for c in cues]
    ok = all(ln["status"] != "flagged" for ln in lines)
    return {"ok": ok, "target_lang": target, "latency_ms": ms, "lines": lines,
            "error": None if ok else "the service answered but the output did not pass validation"}
