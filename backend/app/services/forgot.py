"""A forgotten password: a code that only somebody who controls the server can read, and a new password with it.

The code is written to password-reset.txt in the config folder, and sent to Telegram and Discord when that's switched on.
The sign-in page is told nothing about who has an account. The second step of the sign-in stays on.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import time
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import User
from . import auth, twofactor
from .notify import AMBER, Message, Notifier

log = logging.getLogger(__name__)
FILE = "password-reset.txt"
VALID = 15 * 60


@dataclass
class _Open:
    username: str
    code: str
    until: float


_open: dict[int, _Open] = {}


def _file() -> Path:
    return get_settings().config_dir / FILE


def tidy() -> None:
    """The file holds the codes that still work, and is gone when there are none."""
    now = time.time()
    for uid in [k for k, o in _open.items() if o.until <= now]:
        del _open[uid]
    try:
        if _open:
            _file().write_text("TransArr: codes for a new password. Each works once, for 15 minutes.\n\n"
                               + "".join(f"{o.username}: {o.code}\n" for o in _open.values()), encoding="utf-8")
        else:
            _file().unlink(missing_ok=True)
    except OSError as e:
        log.warning("%s could not be written: %s", FILE, e)


def drop(user_id: int) -> None:
    """The password was changed another way, or the user is gone."""
    if _open.pop(user_id, None):
        tidy()


async def ask(session: AsyncSession, username: str, notifier: Notifier | None, by_message: bool, link: str | None) -> None:
    """Asking again while a code still works changes nothing, so nobody can flood the chat."""
    tidy()
    user = await auth.find_user(session, username)
    if user is None or user.id in _open:
        return
    o = _open[user.id] = _Open(user.username, twofactor.new_code(), time.time() + VALID)
    tidy()
    asyncio.get_running_loop().call_later(VALID + 1, tidy)
    if by_message and notifier:
        async def message() -> Message:
            return Message("🔑", "A new password", f"Somebody asked for a new password for {o.username}. If it wasn't you, do nothing.",
                           [("Code", o.code)], footer="Type it on the sign-in page. It works once, for 15 minutes.", link=link, color=AMBER)

        notifier.later(message)


async def finish(session: AsyncSession, username: str, code: str, password: str) -> User:
    """Raises ValueError with what to tell the person."""
    if len(password) < 8:
        raise ValueError("The new password needs at least 8 characters.")
    tidy()
    user = await auth.find_user(session, username)
    o = _open.get(user.id) if user else None
    if o is None or not hmac.compare_digest(twofactor.tidy(o.code).encode(), twofactor.tidy(code).encode()):
        raise ValueError("This code isn't right, or it's older than 15 minutes.")
    drop(user.id)
    await auth.set_password(session, user, password)
    return user
