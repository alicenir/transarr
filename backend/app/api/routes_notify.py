"""Notifications: send a test, and find the Telegram chat to write to."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..deps import Authed, Services, get_services
from ..services.notify import Message, SendError
from ..settings_store import SettingError, _validate

router = APIRouter(prefix="/api/notifications", tags=["notifications"], dependencies=[Authed])


class TestIn(BaseModel):
    channel: Literal["telegram", "discord"]
    # not saved yet: what was typed in the form. Empty = use the saved value.
    token: str | None = None
    chat: str | None = None
    webhook: str | None = None


class ChatsIn(BaseModel):
    token: str | None = None


@router.post("/test")
async def send_test(body: TestIn, services: Services = Depends(get_services)):
    """Send what a finished title looks like, using the latest real one when there is one."""
    n = services.notifier
    typed = {k: v.strip() for k, v in (("notify_telegram_token", body.token), ("notify_telegram_chat", body.chat),
                                        ("notify_discord_webhook", body.webhook)) if v and v.strip()}
    try:  # the same checks as saving, so a test never goes to an address that isn't Telegram or Discord
        typed = {k: _validate(k, v) for k, v in typed.items()}
    except SettingError as e:
        raise HTTPException(422, str(e)) from e
    message = await n.title_message() or Message(
        "👋", "TransArr is connected", "Messages about finished subtitles, failures and bulk translations will arrive here.",
        link=n._link("/"),
    )
    message.title = f"Test: {message.title}"
    try:
        await n.send(body.channel, message, await n.poster(message.poster_url), typed)
    except SendError as e:
        raise HTTPException(409, str(e)) from e
    return {"ok": True}


@router.post("/telegram/chats")
async def telegram_chats(body: ChatsIn, services: Services = Depends(get_services)):
    try:
        return {"chats": await services.notifier.telegram_chats(body.token.strip() if body.token else None)}
    except SendError as e:
        raise HTTPException(409, str(e)) from e
