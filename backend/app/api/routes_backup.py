"""Backups: list, make one now, download, delete, and restore one (at the next start)."""
from __future__ import annotations

import asyncio
import os
import signal
import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..config import get_settings
from ..db import get_engine, session_factory
from ..deps import Authed
from ..services import backup
from ..services.backup import BackupError
from ..services.journal import Journal

router = APIRouter(prefix="/api/backups", tags=["backups"], dependencies=[Authed])
MAX_UPLOAD = 4 * 1024**3


def in_container() -> bool:
    return Path("/.dockerenv").exists()


def _restart_soon() -> None:
    """Docker starts TransArr again (restart: unless-stopped); a running translation resumes."""
    loop = asyncio.get_running_loop()
    loop.call_later(1.5, os.kill, os.getpid(), signal.SIGTERM)


def _bad(e: BackupError) -> HTTPException:
    return HTTPException(400, str(e))


@router.get("")
async def listing():
    return {"backups": [i.view() for i in backup.listing(get_settings())], "can_restart": in_container()}


@router.post("")
async def make_now():
    try:
        info = await backup.make(get_engine(), get_settings(), "manual")
    except BackupError as e:
        raise _bad(e) from e
    return info.view()


@router.get("/{name}")
async def download(name: str):
    try:
        p = backup.path_of(get_settings(), name)
    except BackupError as e:
        raise HTTPException(404, str(e)) from e
    return FileResponse(p, media_type="application/vnd.sqlite3", filename=name)


@router.delete("/{name}")
async def remove(name: str):
    try:
        backup.path_of(get_settings(), name).unlink()
    except BackupError as e:
        raise HTTPException(404, str(e)) from e
    return {"ok": True}


class RestoreBody(BaseModel):
    name: str


async def _staged(facts: dict, source: str) -> dict:
    await Journal(session_factory()).note(f"A backup ({source}) will be restored at the next start",
                                          None if facts["keys_ok"] else "Its keys were made by another install: type them again in Settings.",
                                          "backup")
    restarting = in_container()
    if restarting:
        _restart_soon()
    return {**facts, "restarting": restarting}


@router.post("/restore")
async def restore(body: RestoreBody):
    s = get_settings()
    try:
        facts = backup.stage(s, backup.path_of(s, body.name))
    except BackupError as e:
        raise _bad(e) from e
    return await _staged(facts, body.name)


@router.post("/upload")
async def restore_upload(request: Request):
    """The raw file as the body, so no form parsing and no size surprise."""
    s = get_settings()
    s.config_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".db", dir=s.config_dir)
    size = 0
    try:
        with os.fdopen(fd, "wb") as fh:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, "That file is too big to be a TransArr backup.")
                fh.write(chunk)
        if not size:
            raise HTTPException(400, "The file was empty.")
        facts = backup.stage(s, Path(tmp))
    except BackupError as e:
        raise _bad(e) from e
    finally:
        Path(tmp).unlink(missing_ok=True)
    return await _staged(facts, "uploaded")
