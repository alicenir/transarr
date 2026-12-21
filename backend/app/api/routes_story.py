"""What the translator knows about a movie or show: story, characters, tone. Read by AI, edited by people."""
from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import languages
from ..config import redact
from ..deps import Authed, Services, get_db, get_services
from ..models import Episode, Movie, Show, Story, TranslationLine, TranslationRequest
from ..services import story
from ..services.router import ProviderError
from ..services.translator import UserError
from .views import iso

router = APIRouter(prefix="/api/story", tags=["story"], dependencies=[Authed])


class CharacterIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    aliases: list[str] = Field(default_factory=list, max_length=5)
    target_name: str = Field("", max_length=100)
    gender: Literal["f", "m", "group", "unknown"] = "unknown"
    note: str = Field("", max_length=120)
    edited: bool = False


class StoryIn(BaseModel):
    summary: str | None = Field(None, max_length=4000)
    characters: list[CharacterIn] | None = Field(None, max_length=60)
    register_: Literal["everyday", "slang", "formal", "period"] | None = Field(None, alias="register")
    swearing: Literal["keep", "soften"] | None = None


class ReadIn(BaseModel):
    target_lang: str | None = None


async def _owner(session: AsyncSession, kind: str, owner_id: int) -> str:
    model = Movie if kind == "movie" else Show
    if await session.get(model, owner_id) is None:
        raise HTTPException(404, f"{kind} not found")
    return f"{kind}_id"


def _target(services: Services, lang: str | None) -> str:
    code = languages.normalize(lang) if lang else services.store["target_languages"][0]
    if not code:
        raise HTTPException(422, "unknown language")
    return code


async def _view(session: AsyncSession, row: Story | None, kind: str, owner_id: int, target: str) -> dict:
    episodes = []
    if kind == "show":
        rows = await session.execute(
            select(Story, Episode).join(Episode, Episode.id == Story.episode_id)
            .where(Episode.show_id == owner_id, Story.target_lang == target)
            .order_by(Episode.season_number, Episode.episode_number)
        )
        episodes = [
            {"episode_id": e.id, "season": e.season_number, "number": e.episode_number, "title": e.title, "summary": s.summary}
            for s, e in rows.unique()
        ]
    return {
        "target_lang": target,
        "summary": row.summary if row else "",
        "characters": json.loads(row.characters_json) if row else [],
        "register": row.register if row else "everyday",
        "swearing": row.swearing if row else "keep",
        "read_at": iso(row.read_at) if row else None,
        "episodes": episodes,
    }


@router.get("/{kind}/{owner_id}")
async def get_story(
    kind: Literal["movie", "show"], owner_id: int, target_lang: str | None = None,
    session: AsyncSession = Depends(get_db), services: Services = Depends(get_services),
):
    column, target = await _owner(session, kind, owner_id), _target(services, target_lang)
    row = (
        await session.execute(select(Story).where(getattr(Story, column) == owner_id, Story.target_lang == target))
    ).scalars().first()
    return await _view(session, row, kind, owner_id, target)


@router.put("/{kind}/{owner_id}")
async def put_story(
    kind: Literal["movie", "show"], owner_id: int, body: StoryIn, target_lang: str | None = None,
    session: AsyncSession = Depends(get_db), services: Services = Depends(get_services),
):
    column, target = await _owner(session, kind, owner_id), _target(services, target_lang)
    row = await story.get_or_create(session, target, column, owner_id)
    if body.summary is not None and body.summary.strip() != row.summary:
        row.summary, row.summary_edited = body.summary.strip(), True
    if body.characters is not None:
        row.characters_json = json.dumps(story.clean_characters([c.model_dump() for c in body.characters]), ensure_ascii=False)
    if body.register_ is not None:
        row.register = body.register_
    if body.swearing is not None:
        row.swearing = body.swearing
    await session.commit()
    return await _view(session, row, kind, owner_id, target)


@router.post("/{kind}/{owner_id}/read")
async def read_now(kind: Literal["movie", "episode"], owner_id: int, body: ReadIn, services: Services = Depends(get_services)):
    """Let the AI read the subtitles now, before anything is translated."""
    ids = {"movie_id": owner_id} if kind == "movie" else {"episode_id": owner_id}
    try:
        await services.translator.read_story(_target(services, body.target_lang), **ids)
    except UserError as e:
        raise HTTPException(409, str(e)) from e
    except (ProviderError, ValueError, OSError) as e:
        raise HTTPException(502, redact(f"The subtitles could not be read: {e}")) from e
    return {"ok": True}


@router.get("/{kind}/{owner_id}/lines")
async def lines_with(
    kind: Literal["movie", "show"], owner_id: int, name: str, limit: int = 6, session: AsyncSession = Depends(get_db)
):
    """Translated lines said by or to a character, to see what a correction changes."""
    rq = select(TranslationRequest).where(TranslationRequest.status.in_(("completed", "needs_review")))
    rq = rq.where(TranslationRequest.movie_id == owner_id) if kind == "movie" else rq.where(
        TranslationRequest.episode_id.in_(select(Episode.id).where(Episode.show_id == owner_id))
    )
    newest: dict[str, TranslationRequest] = {}
    for r in (await session.execute(rq.order_by(TranslationRequest.id))).scalars():
        newest[r.output_path] = r
    ids = [r.id for r in newest.values()]
    match = TranslationLine.request_id.in_(ids) & or_(TranslationLine.speaker == name, TranslationLine.addressee == name)
    rows = list((await session.execute(select(TranslationLine).where(match).order_by(TranslationLine.id))).scalars())
    return {
        "total": sum(1 for ln in rows if ln.status not in ("edited", "passthrough")),
        "request_ids": sorted({ln.request_id for ln in rows}),
        "lines": [
            {"source": ln.source, "target": ln.target, "speaker": ln.speaker, "addressee": ln.addressee} for ln in rows[:limit]
        ],
    }
