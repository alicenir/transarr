"""The Hebrew screen: test clip, players, tricky lines and line layout."""
from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import languages
from ..config import get_settings, redact
from ..deps import Authed, Services, get_db, get_services
from ..models import Player, TranslationRequest
from ..services import screens

router = APIRouter(prefix="/api/screens", tags=["screens"], dependencies=[Authed])


class PlayerIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    result: Literal["perfect", "jumped", "boxes", "boxes_jumped"] | None = None


async def _players(session: AsyncSession) -> list[Player]:
    return list((await session.execute(select(Player).order_by(Player.id))).scalars())


def _advice(players: list[Player]) -> dict | None:
    return screens.advise([(p.name, p.result) for p in players if p.result])


@router.get("")
async def overview(session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    store = services.store
    players = await _players(session)
    folder = await screens.clip_folder(session)
    video, _ = screens.clip_files(folder)
    done = select(func.count(func.distinct(TranslationRequest.output_path))).where(
        TranslationRequest.status.in_(("completed", "needs_review"))
    )
    return {
        "mode": store["rtl_mode"],
        "players": [{"id": p.id, "name": p.name, "result": p.result} for p in players],
        "advice": _advice(players),
        "clip": {"line": screens.CLIP_LINE, "marked": screens.mark_line(screens.CLIP_LINE, "strong"), "name": screens.CLIP_NAME, "folder": str(folder),
                 "ready": await asyncio.to_thread(video.exists)},
        "tricky": screens.tricky_lines(store["rtl_mode"] if store["rtl_mode"] != "plain" else "strong"),
        "max_line_chars": store["max_line_chars"],
        "wraps": screens.wraps(store["max_lines"]),
        "finished_files": (await session.execute(done)).scalar() or 0,
        "rtl_targets": [t for t in store["target_languages"] if languages.is_rtl(t)],
    }


async def _apply(session: AsyncSession, services: Services) -> dict:
    """After every change the files we write follow what the players can show."""
    players = await _players(session)
    advice = _advice(players)
    if advice:
        await services.store.update({"rtl_mode": advice["mode"]})
    return {"players": [{"id": p.id, "name": p.name, "result": p.result} for p in players], "advice": advice,
            "mode": services.store["rtl_mode"]}


@router.post("/players")
async def add_player(body: PlayerIn, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    name = body.name.strip()
    if any(p.name.lower() == name.lower() for p in await _players(session)):
        raise HTTPException(409, "You already have a player with this name.")
    session.add(Player(name=name, result=body.result))
    await session.commit()
    return await _apply(session, services)


@router.put("/players/{player_id}")
async def update_player(
    player_id: int, body: PlayerIn, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)
):
    p = await session.get(Player, player_id)
    if p is None:
        raise HTTPException(404, "player not found")
    p.name, p.result = body.name.strip(), body.result
    await session.commit()
    return await _apply(session, services)


@router.delete("/players/{player_id}")
async def delete_player(player_id: int, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    p = await session.get(Player, player_id)
    if p is not None:
        await session.delete(p)
        await session.commit()
    return await _apply(session, services)


# ============================================================================ test clip
@router.post("/clip")
async def create_clip(session: AsyncSession = Depends(get_db)):
    folder = await screens.clip_folder(session)
    try:
        await screens.create_clip(folder)
    except PermissionError as e:
        raise HTTPException(409, "TransArr can't write to your media folder. Allow writing, or download the clip instead.") from e
    except (OSError, RuntimeError) as e:
        raise HTTPException(502, redact(f"The test clip could not be made: {e}")) from e
    return {"ready": True, "folder": str(folder)}


@router.delete("/clip")
async def delete_clip(session: AsyncSession = Depends(get_db)):
    folder = await screens.clip_folder(session)
    await asyncio.to_thread(screens.remove_clip, folder)
    return {"ready": False}


@router.get("/clip/{part}")
async def download_clip(part: Literal["video", "subtitle"]):
    if part == "subtitle":
        return Response(screens.clip_subtitle().encode("utf-8"), media_type="application/x-subrip",
                        headers={"Content-Disposition": f'attachment; filename="{screens.CLIP_NAME}.he.srt"'})
    cached = get_settings().config_dir / "hebrew-test.mp4"
    if not cached.exists():
        try:
            await screens.make_video(cached)
        except (OSError, RuntimeError) as e:
            raise HTTPException(502, redact(f"The test clip could not be made: {e}")) from e
    return FileResponse(cached, filename=f"{screens.CLIP_NAME}.mp4", media_type="video/mp4")
