"""Health, status, dashboard stats, languages, tasks, logs, auth and the live WebSocket."""
from __future__ import annotations

import asyncio
import contextlib
import shutil
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from sqlalchemy import func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from .. import __version__, languages
from ..config import get_settings
from ..deps import Authed, Services, get_db, get_services, ws_authorised
from ..models import Episode, Movie, Service, Show, StatDaily, TranslationRequest, User
from ..services import auth, forgot, mail, notes, qr, twofactor, updates
from ..services import stats as stats_mod
from ..services.events import bus
from ..services.journal import Journal
from ..services.notify import Message
from ..services.translator import ACTIVE, active_count
from ..settings_store import PORTAINER_HOOK, _validate
from .views import iso

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health")
async def health():
    return {"status": "ok", "version": __version__}


# ============================================================================ auth (public)
class Credentials(BaseModel):
    username: str
    password: str
    code: str | None = None  # the second step, when it's on
    email: str = ""  # only for a new user


@router.get("/auth/state")
async def auth_state(request: Request, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    users = await auth.user_count(session)
    user = await auth.user_for_token(session, request.cookies.get(auth.SESSION_COOKIE))
    return {
        "auth_enabled": services.store["auth_enabled"],
        "has_users": users > 0,
        "user": user.username if user else None,
        "can_register": bool(users and services.store["auth_enabled"] and services.store["register_open"]),
        "two_factor": bool(user and user.totp_on),
        "recovery_left": auth.recovery_left(user) if user else 0,
        "onboarding_done": services.store["onboarding_done"],
    }


@router.get("/auth/picture")
async def sign_in_picture(last: str = "", session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """A title for behind the sign-in form, another one than last time. Public, so nothing more than what the page shows."""
    if not (services.store["auth_enabled"] and services.store["login_pictures"]):
        return None
    wide = [
        select(literal(kind), m.id, m.title, m.year, m.backdrop_url, m.poster_url, m.logo_url).where(m.backdrop_url.is_not(None))
        for kind, m in (("movie", Movie), ("show", Show))
    ]
    rows = (await session.execute(select(union_all(*wide).subquery()).order_by(func.random()).limit(2))).all()
    row = next((r for r in rows if f"{r[0]}-{r[1]}" != last), rows[0] if rows else None)
    if row is None:
        return None
    kind, number, title, year, wide_url, poster, logo = row
    # a poster from Plex, Jellyfin or Emby is kept here and needs a sign-in, so it can't be shown yet
    return {"key": f"{kind}-{number}", "title": title, "year": year, "wide": wide_url, "logo": logo,
            "tall": poster if (poster or "").startswith("http") else None}


@router.post("/auth/login")
async def login(body: Credentials, response: Response, session: AsyncSession = Depends(get_db)):
    try:
        token = await auth.login(session, body.username, body.password, body.code)
    except auth.NeedCode:
        return {"ok": False, "two_factor": True}
    except auth.Waiting as e:
        raise HTTPException(403, "You're registered. Someone who already uses TransArr still has to let you in.") from e
    except auth.WrongCode as e:
        await asyncio.sleep(0.5)
        raise HTTPException(401, str(e)) from e
    if token is None:
        if await forgot.right(session, body.username, body.password):
            return {"ok": False, "new_password": True}  # a temporary one: they choose their own first
        await asyncio.sleep(0.5)
        raise HTTPException(401, "wrong username or password")
    response.set_cookie(
        auth.SESSION_COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="lax", path="/"
    )
    return {"ok": True}


class Forgotten(BaseModel):
    username: str
    temporary: str = ""
    new_password: str = ""


@router.post("/auth/forgot")
async def forgot_password(body: Forgotten, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """Public. The answer is the same whether or not there is such a user."""
    s = services.store
    if s["auth_enabled"]:
        await forgot.ask(session, body.username, s, services.translator.journal, services.notifier)
    await asyncio.sleep(0.5)
    return {"file": forgot.FILE, "by_mail": mail.ready(s),
            "by_message": bool(s["reset_by_message"] and services.notifier and services.notifier.channels())}


@router.post("/auth/forgot/finish")
async def forgot_finish(body: Forgotten, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    try:
        user = await forgot.finish(session, body.username, body.temporary, body.new_password)
    except ValueError as e:
        await asyncio.sleep(0.5)
        raise HTTPException(422, str(e)) from e
    await services.translator.journal.note(f"{user.username} has a new password", "It was set on the sign-in page, with a temporary password.")
    return {"ok": True}


MAX_WAITING = 20


@router.post("/auth/register")
async def register(body: Credentials, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """Public, when it's switched on. The account does nothing until a user lets the person in."""
    s = services.store
    people = list((await session.execute(select(User))).scalars())
    if not (people and s["auth_enabled"] and s["register_open"]):
        raise HTTPException(403, "Registering is switched off here.")
    await asyncio.sleep(0.5)
    if sum(u.waiting for u in people) >= MAX_WAITING:
        raise HTTPException(409, "Too many people are waiting already. Ask someone who uses TransArr.")
    if not body.email.strip():
        raise HTTPException(422, "Fill in your email address.")
    try:
        new = await auth.create_user(session, body.username, body.password, body.email, waiting=True)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    name, link = new.username, f"{s['public_url']}/settings/security" if s["public_url"] else None
    what = f"{name} ({new.email}) registered and waits until one of you lets them in."
    await services.translator.journal.note(f"{name} wants to use TransArr", "Let them in, or not, in Settings, Sign-in and access, Users.", "sign-in")
    if services.notifier:
        async def message() -> Message:
            return Message("👋", "Somebody registered", what, footer="Settings, Sign-in and access, Users", link=link)

        services.notifier.later(message)
    if mail.ready(s):
        for u in people:
            if u.email and not u.waiting:
                forgot.post(s, services.translator.journal, u.email, f"{name} wants to use TransArr",
                            f"Hello {u.username},\n\n{what}\nDo that in Settings, Sign-in and access, Users.\n" + (f"\n{link}\n" if link else ""))
    return {"ok": True}


@router.post("/auth/logout")
async def logout(request: Request, response: Response, session: AsyncSession = Depends(get_db)):
    await auth.logout(session, request.cookies.get(auth.SESSION_COOKIE))
    response.delete_cookie(auth.SESSION_COOKIE, path="/")
    return {"ok": True}


@router.post("/auth/users")
async def create_user(
    body: Credentials, request: Request, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)
):
    """First user can be created by anyone (setup); later ones only by someone who is signed in."""
    if await auth.user_count(session) > 0:
        from ..deps import require_auth

        await require_auth(request)
        await _me(request, session)
    try:
        u = await auth.create_user(session, body.username, body.password, body.email)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return {"ok": True, "username": u.username}


@router.get("/auth/users", dependencies=[Authed])
async def list_users(request: Request, session: AsyncSession = Depends(get_db)):
    me = await _me(request, session)
    people = (await session.execute(select(User).order_by(User.id))).scalars()
    return [{"id": u.id, "username": u.username, "you": u.id == me.id, "email": u.email, "waiting": u.waiting, "two_factor": u.totp_on, "last_login_at": iso(u.last_login_at)} for u in people]


class UserEdit(BaseModel):
    password: str  # of the person who asks
    email: str | None = None  # empty = none
    new_password: str | None = None


async def _person(session: AsyncSession, user_id: int) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(404, "This user was removed already.")
    return user


@router.patch("/auth/users/{user_id}", dependencies=[Authed])
async def edit_user(user_id: int, body: UserEdit, request: Request, session: AsyncSession = Depends(get_db)):
    me = await _me(request, session, body.password)
    user = await _person(session, user_id)
    try:
        if body.new_password and len(body.new_password) < 8:  # before the address is saved
            raise ValueError("The new password needs at least 8 characters.")
        if body.email is not None and body.email.strip() != (user.email or ""):
            await auth.set_email(session, user, body.email)
            forgot.drop(user.id)  # a temporary password went to the old address
        if body.new_password:
            await auth.set_password(session, user, body.new_password, request.cookies.get(auth.SESSION_COOKIE) if user.id == me.id else None)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    if body.new_password:
        forgot.drop(user.id)
    return {"ok": True}


@router.post("/auth/users/{user_id}/let-in", dependencies=[Authed])
async def let_in(user_id: int, request: Request, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    await _me(request, session)
    user = await _person(session, user_id)
    if user.waiting:
        user.waiting = False
        await session.commit()
        if user.email and mail.ready(services.store):
            link = services.store["public_url"]
            forgot.post(services.store, services.translator.journal, user.email, "You can use TransArr now",
                        f"Hello {user.username},\n\nYou can sign in to TransArr now, with the username and password you chose.\n" + (f"\n{link}\n" if link else ""))
    return {"ok": True}


class MailTest(BaseModel):
    """What was typed in the form. No password = use the saved one."""
    host: str
    port: int
    security: str
    username: str = ""
    password: str | None = None
    sender: str = ""
    to: str


@router.post("/auth/mail/test", dependencies=[Authed])
async def test_mail(body: MailTest, services: Services = Depends(get_services)):
    typed = {"mail_host": body.host, "mail_port": body.port, "mail_security": body.security, "mail_username": body.username, "mail_from": body.sender}
    if body.password:
        typed["mail_password"] = body.password
    try:
        typed = {k: _validate(k, v) for k, v in typed.items()}
        await mail.send(services.store, mail.clean(body.to), "TransArr can send you email",
                        "This is a test. Temporary passwords for people who forgot theirs will come from this address.\n", typed)
    except ValueError as e:  # also a setting that can't be right
        raise HTTPException(422, str(e)) from e
    except mail.MailError as e:
        raise HTTPException(409, str(e)) from e
    return {"ok": True}


@router.delete("/auth/users/{user_id}", dependencies=[Authed])
async def remove_user(user_id: int, request: Request, session: AsyncSession = Depends(get_db)):
    me = await _me(request, session)
    if user_id == me.id:  # so there is always somebody left who can sign in
        raise HTTPException(409, "You can't remove yourself. Another user can do that.")
    await auth.remove_user(session, await _person(session, user_id))
    forgot.drop(user_id)
    return {"ok": True}


class SecondStep(BaseModel):
    password: str = ""
    code: str = ""


async def _me(request: Request, session: AsyncSession, password: str | None = None) -> User:
    """The person who is signed in; an API key is nobody. With a password: it must be theirs."""
    user = await auth.user_for_token(session, request.cookies.get(auth.SESSION_COOKIE))
    if user is None:
        raise HTTPException(403, "Sign in first.")
    if password is not None and not auth.verify_password(password, user.password_hash):
        await asyncio.sleep(0.5)
        raise HTTPException(422, "This password isn't right.")
    return user


async def _code(session: AsyncSession, user: User, code: str) -> None:
    try:
        await auth.use_code(session, user, code)
    except auth.WrongCode as e:
        raise HTTPException(422, str(e)) from e


@router.post("/auth/two-factor/start", dependencies=[Authed])
async def two_factor_start(body: SecondStep, request: Request, session: AsyncSession = Depends(get_db)):
    user = await _me(request, session, body.password)
    if user.totp_on:
        raise HTTPException(409, "Two-step sign-in is on already.")
    secret = await auth.two_factor_begin(session, user)
    return {"secret": secret, "qr": qr.drawing(twofactor.app_address(secret, user.username))}


@router.post("/auth/two-factor/on", dependencies=[Authed])
async def two_factor_on(body: SecondStep, request: Request, session: AsyncSession = Depends(get_db)):
    user = await _me(request, session)
    if user.totp_on:
        raise HTTPException(409, "Two-step sign-in is on already.")
    try:
        return {"recovery": await auth.two_factor_on(session, user, body.code, request.cookies.get(auth.SESSION_COOKIE))}
    except auth.WrongCode as e:
        raise HTTPException(422, str(e)) from e


@router.post("/auth/two-factor/recovery", dependencies=[Authed])
async def two_factor_recovery(body: SecondStep, request: Request, session: AsyncSession = Depends(get_db)):
    user = await _me(request, session, body.password)
    if not user.totp_on:
        raise HTTPException(409, "Two-step sign-in is off.")
    await _code(session, user, body.code)
    return {"recovery": await auth.new_recovery(session, user)}


@router.post("/auth/two-factor/off", dependencies=[Authed])
async def two_factor_off(body: SecondStep, request: Request, session: AsyncSession = Depends(get_db)):
    user = await _me(request, session, body.password)
    if user.totp_on:
        await _code(session, user, body.code)
    await auth.two_factor_off(session, user)
    return {"ok": True}


# ============================================================================ status / stats
@router.get("/status", dependencies=[Authed])
async def status(session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    s = get_settings()
    n_services = (await session.execute(select(func.count()).select_from(Service).where(Service.enabled.is_(True)))).scalar()
    return {
        "version": __version__,
        "update": updates.available(services.store),
        "whats_new": services.store["onboarding_done"] and services.store["notes_seen"] != __version__,
        "updating": services.store["update_pending"] or None,
        "update_problem": services.store["update_problem"] or None,
        "ffprobe": shutil.which("ffprobe") is not None,
        "media_dir": str(s.media_dir),
        "media_dir_exists": s.media_dir.exists(),
        "radarr": services.store.radarr_configured(),
        "sonarr": services.store.sonarr_configured(),
        "bazarr": services.store.bazarr_configured(),
        "folders": services.folders.active,
        "services": n_services,
        "active": await active_count(session),
        "paused": services.translator.paused,
        "open_failures": await Journal.open_failures(session),
        "target_languages": services.store["target_languages"],
        "onboarding_done": services.store["onboarding_done"],
        "budget": (await services.budget.current(session)).view() if services.budget and services.store["budget_enabled"] else None,
    }


@router.get("/stats", dependencies=[Authed])
async def stats(days: int = 30, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    since = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    daily = [
        {"date": r.date, "files": r.files, "lines": r.lines, "characters": r.characters, "cost_usd": round(r.cost_usd, 4)}
        for r in (await session.execute(select(StatDaily).where(StatDaily.date >= since).order_by(StatDaily.date))).scalars()
    ]
    totals = (
        await session.execute(
            select(func.coalesce(func.sum(StatDaily.files), 0), func.coalesce(func.sum(StatDaily.lines), 0),
                   func.coalesce(func.sum(StatDaily.cost_usd), 0.0))
        )
    ).one()
    by_status = dict(
        (await session.execute(select(TranslationRequest.status, func.count()).group_by(TranslationRequest.status))).all()
    )
    by_target = dict(
        (await session.execute(
            select(TranslationRequest.target_lang, func.count())
            .where(TranslationRequest.status.in_(("completed", "needs_review")))
            .group_by(TranslationRequest.target_lang)
        )).all()
    )
    counts = {
        "movies": (await session.execute(select(func.count()).select_from(Movie))).scalar(),
        "shows": (await session.execute(select(func.count()).select_from(Show))).scalar(),
        "episodes": (await session.execute(select(func.count()).select_from(Episode))).scalar(),
    }
    from .routes_library import library_gaps

    counts.update(await library_gaps(session, services))
    recent = (
        await session.execute(
            select(TranslationRequest).where(TranslationRequest.status.not_in(ACTIVE))
            .order_by(TranslationRequest.completed_at.desc().nulls_last()).limit(8)
        )
    ).scalars()
    from ..services.translator import request_summary

    return {
        "daily": daily,
        "totals": {"files": totals[0], "lines": totals[1], "cost_usd": round(float(totals[2]), 4)},
        "by_status": by_status,
        "by_target": by_target,
        "library": counts,
        "recent": [request_summary(r) for r in recent],
    }


@router.get("/dashboard", dependencies=[Authed])
async def dashboard(days: int = 30, session: AsyncSession = Depends(get_db), services: Services = Depends(get_services)):
    """The Stats page: library coverage now, and translation activity over the last ``days`` (0 = all time)."""
    return await stats_mod.dashboard(session, services.store, days)


@router.get("/languages")
async def language_catalog():
    return languages.catalog()


# ============================================================================ tasks
@router.get("/tasks", dependencies=[Authed])
async def list_tasks(services: Services = Depends(get_services)):
    return await services.tasks.describe()


@router.post("/tasks/{name}/run", dependencies=[Authed])
async def run_task(name: str, services: Services = Depends(get_services)):
    try:
        started = services.tasks.run_now(name)
    except KeyError as e:
        raise HTTPException(404, "unknown task") from e
    return {"started": started}


@router.post("/updates/check", dependencies=[Authed])
async def check_for_update(services: Services = Depends(get_services)):
    """Look for a new version now. Works too when looking by itself is switched off."""
    try:
        return await services.updater.check()
    except updates.CannotLook as e:
        raise HTTPException(502, f"{e}. Check that TransArr can reach the internet, then try again.") from e


@router.post("/updates/opened", dependencies=[Authed])
async def opened(services: Services = Depends(get_services)):
    """Someone opened TransArr or signed in: a good moment to look. The answer comes over the WebSocket, as task.state."""
    return {"looking": services.tasks.run_if_older("updates", updates.LOOK_AGAIN)}


@router.get("/updates/notes", dependencies=[Authed])
async def release_notes(services: Services = Depends(get_services)):
    """What this version and the ones before it changed, and what a newer one brings."""
    latest = services.store["latest_version"]
    return {"notes": notes.ours(), "coming": await notes.coming(latest, services.updater.http) if updates.newer(latest) else []}


@router.post("/updates/notes/seen", dependencies=[Authed])
async def release_notes_seen(services: Services = Depends(get_services)):
    await services.store.update({"notes_seen": __version__})
    return {"ok": True}


class UpdateLink(BaseModel):
    link: str


@router.post("/updates/link", dependencies=[Authed])
async def set_update_link(body: UpdateLink, services: Services = Depends(get_services)):
    """Save the stack's webhook after making sure Portainer is there."""
    link = body.link.strip()
    if not PORTAINER_HOOK.fullmatch(link):
        raise HTTPException(422, "This isn't the webhook of a Portainer stack. Copy it from the stack's page, under GitOps updates, Webhook.")
    try:
        await services.updater.test_link(link)
    except updates.CannotUpdate as e:
        raise HTTPException(502, str(e)) from e
    await services.store.update({"update_hook": link})
    return {"ok": True}


@router.post("/updates/start", dependencies=[Authed], status_code=202)
async def start_update(services: Services = Depends(get_services)):
    try:
        return {"updating": await services.updater.start()}
    except updates.CannotUpdate as e:
        raise HTTPException(409 if isinstance(e, updates.NotYet) else 502, str(e)) from e


# ============================================================================ live updates
@router.websocket("/ws")
async def ws(websocket: WebSocket):
    if not await ws_authorised(websocket):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    q = bus.subscribe()
    try:
        services: Services = websocket.app.state.services
        async with services.sessionmaker() as session:
            await websocket.send_json({"type": "active.count", "data": {"count": await active_count(session)}})
        while True:
            try:
                msg = await asyncio.wait_for(q.get(), timeout=25)
            except asyncio.TimeoutError:
                msg = {"type": "ping", "data": {}}
            await websocket.send_json(msg)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        bus.unsubscribe(q)
        with contextlib.suppress(Exception):
            await websocket.close()
