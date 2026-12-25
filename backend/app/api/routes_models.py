"""Which model to use: the recommendations and the blind test."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import Authed, Services, get_db, get_services
from ..models import Service
from ..services.advice import TEST_LINES
from ..services.prices import prices_for

router = APIRouter(prefix="/api/models", tags=["models"], dependencies=[Authed])


class ModelRef(BaseModel):
    service_id: int
    model: str = Field(min_length=1, max_length=200)


class BlindBody(BaseModel):
    request_id: int
    models: list[ModelRef] = Field(min_length=2, max_length=4)


class Choice(BaseModel):
    choice: str = Field(max_length=10)  # a letter, or "same"


@router.get("/advice")
async def advice(services: Services = Depends(get_services)):
    return await services.advisor.overview()


@router.post("/use")
async def use(body: ModelRef, session: AsyncSession = Depends(get_db)):
    """A person makes this the usual model: its service goes first and uses it from the next translation on."""
    rows = list((await session.execute(select(Service).order_by(Service.position, Service.id))).scalars())
    s = next((r for r in rows if r.id == body.service_id), None)
    if s is None:
        raise HTTPException(404, "That service was removed.")
    if s.model != body.model:
        s.model = body.model
        s.cost_per_1m_in, s.cost_per_1m_out = prices_for(s.provider, body.model, 0, 0)
    s.enabled = True
    for i, r in enumerate([s, *(r for r in rows if r is not s)]):
        r.position = i
    await session.commit()
    return {"ok": True}


@router.post("/blind")
async def blind(body: BlindBody, services: Services = Depends(get_services)):
    """The same lines through each model. The answer has letters, not names."""
    try:
        return await services.blind.start(body.request_id, [(m.service_id, m.model) for m in body.models], TEST_LINES)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/blind/{test_id}/choose")
async def choose(test_id: int, body: Choice, services: Services = Depends(get_services)):
    try:
        return await services.blind.choose(test_id, body.choice)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.delete("/blind")
async def forget(services: Services = Depends(get_services)):
    await services.blind.forget()
    return {"ok": True}
