"""Optional login: scrypt password hashes, cookie sessions, and an API key for scripts/webhooks."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import decrypt_secret, encrypt_secret
from ..models import AuthSession, User
from . import mail, twofactor

log = logging.getLogger(__name__)

SESSION_COOKIE = "transarr_session"
SESSION_DAYS = 30
_N, _R, _P = 2**14, 8, 1
CODE_TRIES, CODE_WAIT = 5, 15 * 60  # six digits can be guessed when nobody counts
_tries: dict[int, list[float]] = {}


class NeedCode(Exception):
    """The password is right; the second step is missing."""


class Waiting(Exception):
    """Registered, but nobody let them in yet."""


class WrongCode(Exception):
    """Said plainly, for the page."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return "scrypt$%d$%d$%d$%s$%s" % (
        _N, _R, _P, base64.b64encode(salt).decode(), base64.b64encode(dk).decode(),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_b64, dk_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        dk = hashlib.scrypt(
            password.encode(), salt=base64.b64decode(salt_b64), n=int(n), r=int(r), p=int(p), dklen=32
        )
        return hmac.compare_digest(dk, base64.b64decode(dk_b64))
    except (ValueError, TypeError):
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def user_count(session: AsyncSession) -> int:
    return int((await session.execute(select(func.count()).select_from(User))).scalar() or 0)


async def _free(session: AsyncSession, name: str, but: int | None = None) -> bool:
    """Nobody else signs in with this, as a username or as an email address."""
    rows = await session.execute(select(User.id, User.username, User.email))
    return name.casefold() not in {x.casefold() for uid, *both in rows if uid != but for x in both if x}


async def set_email(session: AsyncSession, u: User, email: str) -> None:
    email = mail.clean(email) if email.strip() else ""
    if email and not await _free(session, email, u.id):
        raise ValueError("Another user has this email address.")
    u.email = email or None
    await session.commit()


async def create_user(session: AsyncSession, username: str, password: str, email: str = "", waiting: bool = False) -> User:
    username = username.strip()
    if not username or len(username) > 100 or not username.isprintable() or len(password) < 8:
        raise ValueError("username required and password must be at least 8 characters")
    email = mail.clean(email) if email.strip() else ""
    if not await _free(session, username):
        raise ValueError("username already exists")
    if email and not await _free(session, email):
        raise ValueError("Another user has this email address.")
    u = User(username=username, password_hash=hash_password(password), email=email or None, waiting=waiting)
    session.add(u)
    await session.commit()
    return u


async def find_user(session: AsyncSession, username: str) -> User | None:
    """By username or email address. Capitals don't matter, a phone likes to add one; when two names differ only in that,
    the exact one counts."""
    name = username.strip()
    people = list((await session.execute(select(User))).scalars())
    alike = [u for u in people if u.username.casefold() == name.casefold()] or [u for u in people if u.email and u.email.casefold() == name.casefold()]
    return next((u for u in alike if u.username == name), alike[0] if len(alike) == 1 else None)


async def set_password(session: AsyncSession, u: User, password: str, keep_token: str | None = None) -> None:
    """Whoever knew the old password is signed out; only the device that changed it stays."""
    if len(password) < 8:
        raise ValueError("The new password needs at least 8 characters.")
    u.password_hash = hash_password(password)
    await session.execute(delete(AuthSession).where(AuthSession.user_id == u.id, AuthSession.token_hash != _token_hash(keep_token or "")))
    await session.commit()


async def remove_user(session: AsyncSession, u: User) -> None:
    await session.execute(delete(AuthSession).where(AuthSession.user_id == u.id))
    _tries.pop(u.id, None)  # the number may be given out again
    await session.delete(u)
    await session.commit()


async def login(session: AsyncSession, username: str, password: str, code: str | None = None) -> str | None:
    u = await find_user(session, username)
    if u is None or not verify_password(password, u.password_hash):
        hash_password("timing-equaliser")  # keep timing similar for unknown users
        return None
    if u.waiting:
        raise Waiting
    if u.totp_on:
        if not (code or "").strip():
            raise NeedCode
        await use_code(session, u, code or "")
    token = secrets.token_urlsafe(32)
    session.add(AuthSession(token_hash=_token_hash(token), user_id=u.id, expires_at=utcnow() + timedelta(days=SESSION_DAYS)))
    u.last_login_at = utcnow()
    await session.commit()
    return token


async def use_code(session: AsyncSession, u: User, code: str) -> None:
    """Six digits from the app or a recovery code. Each counts once; too many wrong ones and it has to wait."""
    now = time.time()
    tries = _tries[u.id] = [t for t in _tries.get(u.id, []) if now - t < CODE_WAIT]
    if len(tries) >= CODE_TRIES:
        raise WrongCode("Too many wrong codes. Wait 15 minutes, then try again.")
    tries.append(now)  # counted before looking, so many at once don't slip through
    typed = twofactor.tidy(code)
    good = False
    if len(typed) == 6 and typed.isdigit():
        secret = decrypt_secret(u.totp_enc)
        step = twofactor.matching_step(secret, typed, now, u.totp_last) if secret else None
        if step is not None:
            used = update(User).where(User.id == u.id, User.totp_last < step).values(totp_last=step)
            good = (await session.execute(used)).rowcount == 1
    elif (h := twofactor.recovery_hash(typed)) in (left := json.loads(u.recovery_json or "[]")):
        spent = update(User).where(User.id == u.id, User.recovery_json == u.recovery_json).values(recovery_json=json.dumps([x for x in left if x != h]))
        good = (await session.execute(spent)).rowcount == 1
    await session.commit()
    await session.refresh(u)
    if not good:
        log.warning("Sign-in: a wrong code for the second step")
        raise WrongCode("This code isn't right. Codes change every 30 seconds, and each one works once.")
    _tries.pop(u.id, None)


def recovery_left(u: User) -> int:
    return len(json.loads(u.recovery_json or "[]"))


async def two_factor_begin(session: AsyncSession, u: User) -> str:
    """A new secret, which counts only after a code from the app has shown that it arrived there."""
    secret = twofactor.new_secret()
    u.totp_enc = encrypt_secret(secret)
    await session.commit()
    return secret


async def two_factor_on(session: AsyncSession, u: User, code: str, keep_token: str | None) -> list[str]:
    """Checks the first code, switches it on, signs out everywhere else and returns the recovery codes."""
    if not u.totp_enc:
        raise WrongCode("Start again: the code to scan is gone.")
    u.recovery_json, u.totp_last = None, 0
    await session.commit()
    await use_code(session, u, code)
    u.totp_on = True
    await session.execute(delete(AuthSession).where(AuthSession.user_id == u.id, AuthSession.token_hash != _token_hash(keep_token or "")))
    return await new_recovery(session, u)


async def new_recovery(session: AsyncSession, u: User) -> list[str]:
    codes = twofactor.new_recovery_codes()
    u.recovery_json = json.dumps([twofactor.recovery_hash(c) for c in codes])
    await session.commit()
    return codes


async def two_factor_off(session: AsyncSession, u: User) -> None:
    u.totp_on, u.totp_enc, u.totp_last, u.recovery_json = False, None, 0, None
    await session.commit()


async def user_for_token(session: AsyncSession, token: str | None) -> User | None:
    if not token:
        return None
    s = await session.get(AuthSession, _token_hash(token))
    if s is None:
        return None
    exp = s.expires_at if s.expires_at.tzinfo else s.expires_at.replace(tzinfo=timezone.utc)
    if exp < utcnow():
        await session.delete(s)
        await session.commit()
        return None
    return await session.get(User, s.user_id)


async def logout(session: AsyncSession, token: str | None) -> None:
    if token:
        s = await session.get(AuthSession, _token_hash(token))
        if s is not None:
            await session.delete(s)
            await session.commit()


def api_key_ok(provided: str | None, expected: str) -> bool:
    return bool(provided and expected) and hmac.compare_digest(provided, expected)
