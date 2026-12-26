"""A forgotten password: a temporary one, with which a person chooses a new one.

It goes to the person's email address, to password-reset.txt in the config folder (for whoever controls the server), and to
Telegram and Discord when that's switched on. The old password keeps working until a new one is chosen, so a stranger can't
lock anybody out, and the sign-in page is told nothing about who has an account. The second step of the sign-in stays on.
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
from ..settings_store import SettingsStore
from . import auth, mail, twofactor
from .journal import Journal, Problem
from .notify import AMBER, Message, Notifier

log = logging.getLogger(__name__)
FILE = "password-reset.txt"
VALID = 60 * 60  # mail can take a while
AGAIN = 5 * 60  # asking again sends the same one again, but not more often than this


@dataclass
class _Open:
    username: str
    password: str
    until: float
    sent: float


_open: dict[int, _Open] = {}
_sending: set[asyncio.Task] = set()


def _file() -> Path:
    return get_settings().config_dir / FILE


def tidy() -> None:
    """The file holds what still works, and is gone when there is nothing."""
    now = time.time()
    for uid in [k for k, o in _open.items() if o.until <= now]:
        del _open[uid]
    try:
        if _open:
            _file().write_text("TransArr: temporary passwords. Each works for an hour, until a new password is chosen.\n\n"
                               + "".join(f"{o.username}: {o.password}\n" for o in _open.values()), encoding="utf-8")
        else:
            _file().unlink(missing_ok=True)
    except OSError as e:
        log.warning("%s could not be written: %s", FILE, e)


def drop(user_id: int) -> None:
    """The password or address was changed another way, or the user is gone."""
    if _open.pop(user_id, None):
        tidy()


def post(store: SettingsStore, journal: Journal, to: str, subject: str, text: str) -> None:
    """In the background: the page never learns whether there was anybody to write to."""
    async def go() -> None:
        try:
            await mail.send(store, to, subject, text)
            await journal.resolve("mail")
        except mail.MailError as e:
            await journal.fail(Problem("An email could not be sent", f"{e} The settings are in Sign-in and access, Email.", key="mail"), "sign-in")

    task = asyncio.create_task(go())
    _sending.add(task)
    task.add_done_callback(_sending.discard)


async def drain() -> None:
    while _sending:
        await asyncio.gather(*list(_sending), return_exceptions=True)


async def ask(session: AsyncSession, username: str, store: SettingsStore, journal: Journal, notifier: Notifier | None) -> None:
    tidy()
    user = await auth.find_user(session, username)
    now = time.time()
    if user is None or user.waiting:
        return
    o = _open.get(user.id)
    if o and now - o.sent < AGAIN:
        return
    if o:
        o.sent = now
    else:
        o = _open[user.id] = _Open(user.username, twofactor.new_code(), now + VALID, now)
        tidy()
        asyncio.get_running_loop().call_later(VALID + 1, tidy)
    link = store["public_url"]
    if user.email and mail.ready(store):
        post(store, journal, user.email, "Your temporary password for TransArr", (
            f"Hello {o.username},\n\nYour temporary password for TransArr is:\n\n    {o.password}\n\n"
            "Sign in with it, and TransArr asks you to choose a new password. It works for an hour.\n"
            + (f"\n{link}\n" if link else "")
            + "\nIf you didn't ask for this, do nothing. Your own password still works.\n"))
    if store["reset_by_message"] and notifier:
        async def message() -> Message:
            return Message("🔑", "A temporary password", f"{o.username} forgot their password. If nobody asked for this, do nothing.",
                           [("Temporary password", o.password)], footer="Sign in with it and choose a new password. It works for an hour.",
                           link=link or None, color=AMBER)

        notifier.later(message)


async def right(session: AsyncSession, username: str, password: str) -> User | None:
    """The user this temporary password belongs to."""
    tidy()
    user = await auth.find_user(session, username)
    o = _open.get(user.id) if user else None
    if o and hmac.compare_digest(twofactor.tidy(o.password).encode(), twofactor.tidy(password).encode()):
        return user
    return None


async def finish(session: AsyncSession, username: str, temporary: str, password: str) -> User:
    """Raises ValueError with what to tell the person."""
    if len(password) < 8:
        raise ValueError("The new password needs at least 8 characters.")
    user = await right(session, username, temporary)
    if user is None:
        raise ValueError("This temporary password isn't right, or it's older than an hour.")
    if twofactor.tidy(password) == twofactor.tidy(temporary):
        raise ValueError("Choose another password than the temporary one.")
    drop(user.id)
    await auth.set_password(session, user, password)
    return user
