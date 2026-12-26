"""Folders TransArr looks through itself: pick one, see what is in it, name what couldn't be read."""
from __future__ import annotations

import asyncio
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..config import redact
from ..connectors.base import ArrError
from ..connectors.tmdb import TmdbClient
from ..deps import Authed, Services, get_services
from ..services import artwork
from ..services.folders import FolderError, browse

router = APIRouter(prefix="/api", tags=["folders"], dependencies=[Authed])
Kind = Literal["movies", "shows", "mixed"]


class FolderIn(BaseModel):
    path: str = Field(min_length=1, max_length=1000)
    kind: Kind


@router.get("/folders")
async def list_folders(services: Services = Depends(get_services)):
    return {"folders": await services.folders.listing(), "looking": services.tasks.is_running("folders_sync")}


@router.get("/folders/browse")
async def browse_folders(path: str | None = None):
    try:
        return await asyncio.to_thread(browse, path)
    except FolderError as e:
        raise HTTPException(422, str(e)) from e


@router.post("/folders/preview")
async def preview_folder(body: FolderIn, services: Services = Depends(get_services)):
    try:
        return await services.folders.preview(body.path, body.kind)
    except FolderError as e:
        raise HTTPException(422, str(e)) from e


@router.post("/folders")
async def add_folder(body: FolderIn, services: Services = Depends(get_services)):
    try:
        folder_id = await services.folders.add(body.path, body.kind)
    except FolderError as e:
        raise HTTPException(422, str(e)) from e
    services.folders.look_soon()
    return {"id": folder_id}


class KindIn(BaseModel):
    kind: Kind


@router.patch("/folders/{folder_id}")
async def change_folder(folder_id: int, body: KindIn, services: Services = Depends(get_services)):
    try:
        await services.folders.change(folder_id, body.kind)
    except FolderError as e:
        raise HTTPException(404, str(e)) from e
    services.folders.look_soon()
    return {"ok": True}


@router.delete("/folders/{folder_id}")
async def remove_folder(folder_id: int, services: Services = Depends(get_services)):
    return {"removed": await services.folders.remove(folder_id)}


# ============================================================================ names
class NameIn(BaseModel):
    path: str = Field(min_length=1, max_length=1000)
    whole_folder: bool = False
    kind: Literal["movie", "episode"]
    title: str = Field(min_length=1, max_length=300)
    year: int | None = Field(None, ge=1880, le=2100)
    season: int | None = Field(None, ge=0, le=9999)
    episode: int | None = Field(None, ge=0, le=9999)


@router.post("/folders/names")
async def name_file(body: NameIn, services: Services = Depends(get_services)):
    await services.folders.say_file(body.path, body.whole_folder, body.kind, body.title.strip(), body.year, body.season, body.episode)
    services.folders.look_soon()
    return {"ok": True}


class LeaveOut(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=1000)


@router.post("/folders/leave-out")
async def leave_out(body: LeaveOut, services: Services = Depends(get_services)):
    await services.folders.leave_out(body.paths)
    services.folders.look_soon()
    return {"ok": True}


@router.post("/folders/take-back")
async def take_back(services: Services = Depends(get_services)):
    await services.folders.take_back()
    services.folders.look_soon()
    return {"ok": True}


class RenameIn(BaseModel):
    movie_id: int | None = None
    show_id: int | None = None
    title: str = Field(min_length=1, max_length=300)
    year: int | None = Field(None, ge=1880, le=2100)
    tmdb_id: int | None = None


@router.post("/folders/rename")
async def rename_title(body: RenameIn, services: Services = Depends(get_services)):
    if (body.movie_id is None) == (body.show_id is None):
        raise HTTPException(422, "one movie or one show")
    try:
        joins = await services.folders.rename(body.title.strip(), body.year, body.tmdb_id, body.movie_id, body.show_id)
    except FolderError as e:
        raise HTTPException(422, str(e)) from e
    if joins:
        services.folders.look_soon()
    return {"joins": joins}


# ============================================================================ TMDB
class TmdbKey(BaseModel):
    api_key: str = Field(min_length=8, max_length=1000)


@router.post("/folders/tmdb")
async def save_tmdb_key(body: TmdbKey, services: Services = Depends(get_services)):
    """Try the key first; only one that works is saved."""
    key = body.api_key.strip()
    try:
        await TmdbClient(key, client=services.http).system_status()
    except (ArrError, httpx.HTTPError) as e:
        return {"ok": False, "error": redact(str(e))}
    await services.store.update({"tmdb_api_key": key})
    await services.folders.look_up_again()
    services.folders.look_soon()
    return {"ok": True}


@router.get("/folders/tmdb/search")
async def search_tmdb(kind: Literal["movie", "show"], title: str, year: int | None = None, services: Services = Depends(get_services)):
    client = services.folders.artwork.tmdb()
    if client is None:
        return []
    try:
        return [f.view() for f in (await client.search(kind, title.strip(), year))[:8]]
    except (ArrError, httpx.HTTPError) as e:
        raise HTTPException(502, "TMDB didn't answer. Type the title instead.") from e


@router.get("/posters/{name}")
async def poster(name: str):
    p = artwork.local_file(artwork.LOCAL + name)
    if p is None or not p.is_file():
        raise HTTPException(404)
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})
