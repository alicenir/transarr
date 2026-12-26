"""Watch now (beta): the part that is about to be watched is translated first."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import Authed, Services, get_db, get_services
from ..models import TranslationRequest
from ..services.translator import ACTIVE, request_summary
from ..services.watchnow import CannotWatch

router = APIRouter(prefix="/api/watch", tags=["watch"], dependencies=[Authed])


class Title(BaseModel):
    movie_id: int | None = None
    episode_id: int | None = None

    @model_validator(mode="after")
    def one(self) -> Title:
        if (self.movie_id is None) == (self.episode_id is None):
            raise ValueError("give movie_id or episode_id")
        return self


class Session(BaseModel):
    session: str = Field(min_length=1, max_length=200)


@router.get("")
async def under_way(session: AsyncSession = Depends(get_db)):
    """The titles that are being translated for watching now."""
    rows = (await session.execute(select(TranslationRequest).where(TranslationRequest.status.in_(ACTIVE)))).scalars()
    return [s for r in rows if (s := request_summary(r))["watch"]]


@router.post("")
async def start(body: Title, services: Services = Depends(get_services)):
    try:
        return await services.watch.start(body.movie_id, body.episode_id)
    except CannotWatch as e:
        raise HTTPException(409, str(e)) from e


@router.get("/playing")
async def playing(services: Services = Depends(get_services)):
    """What is on in Plex, Jellyfin and Emby right now."""
    return await services.watch.on_now()


@router.post("/try")
async def try_reload(body: Session, services: Services = Depends(get_services)):
    """Start what is on again at the same second with the subtitle it already has. Changes no file."""
    try:
        return {"worked": await services.watch.try_reload(body.session)}
    except CannotWatch as e:
        raise HTTPException(409, str(e)) from e
