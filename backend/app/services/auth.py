"""Optional login: scrypt password hashes, cookie sessions, and an API key for scripts/webhooks."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import AuthSession, User

SESSION_COOKIE = "transarr_session"
SESSION_DAYS = 30
_N, _R, _P = 2**14, 8, 1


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


async def create_user(session: AsyncSession, username: str, password: str) -> User:
    username = username.strip()
    if not username or len(password) < 8:
        raise ValueError("username required and password must be at least 8 characters")
    if (await session.execute(select(User).where(User.username == username))).scalar_one_or_none():
        raise ValueError("username already exists")
    u = User(username=username, password_hash=hash_password(password))
    session.add(u)
    await session.commit()
    return u


async def login(session: AsyncSession, username: str, password: str) -> str | None:
    u = (await session.execute(select(User).where(User.username == username.strip()))).scalar_one_or_none()
    if u is None or not verify_password(password, u.password_hash):
        hash_password("timing-equaliser")  # keep timing similar for unknown users
        return None
    token = secrets.token_urlsafe(32)
    session.add(AuthSession(token_hash=_token_hash(token), user_id=u.id, expires_at=utcnow() + timedelta(days=SESSION_DAYS)))
    u.last_login_at = utcnow()
    await session.commit()
    return token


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
