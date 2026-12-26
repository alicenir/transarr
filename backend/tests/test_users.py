"""More than one person: adding, changing a password, removing."""
import sqlite3

import httpx
import pytest

from app import unlock
from app.models import User
from app.services import auth

PW = "correct horse"


def browser(client) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=client._transport, base_url="http://test")


async def sign_in(c, name, password=PW):
    return await c.post("/api/auth/login", json={"username": name, "password": password})


@pytest.fixture
async def admin(client):
    await client.post("/api/auth/users", json={"username": "admin", "password": PW})
    await sign_in(client, "admin")
    await client.patch("/api/settings", json={"auth_enabled": True})
    return client


async def test_users(admin, services):
    assert (await admin.post("/api/auth/users", json={"username": "ADMIN", "password": PW})).status_code == 422  # too alike
    assert (await admin.post("/api/auth/users", json={"username": "dana", "password": "short"})).status_code == 422
    assert (await admin.post("/api/auth/users", json={"username": "dana", "password": "first-password"})).status_code == 200
    me, dana = (await admin.get("/api/auth/users")).json()
    assert me["you"] and me["last_login_at"] and not dana["you"] and dana["last_login_at"] is None
    assert "password" not in str(dana)

    async with browser(admin) as c:
        assert (await sign_in(c, " Dana", "first-password")).status_code == 200  # the way a phone types it
        async with services.sessionmaker() as s:  # from before names that look alike were refused
            s.add(User(username="DANA", password_hash=auth.hash_password(PW)))
            await s.commit()
        assert (await sign_in(c, "DANA")).status_code == 200 and (await sign_in(c, "dana", "first-password")).status_code == 200
        assert (await sign_in(c, "Dana", "first-password")).status_code == 401  # which of the two?
        async with services.sessionmaker() as s:
            await s.delete(await auth.find_user(s, "DANA"))
            await s.commit()
    async with browser(admin) as tablet, browser(admin) as phone:
        for c in (tablet, phone):
            assert (await sign_in(c, "dana", "first-password")).status_code == 200
        url = f"/api/auth/users/{dana['id']}"
        # their own password: this device stays, the other one goes
        assert (await phone.post(f"{url}/password", json={"password": "wrong", "new_password": "second-password"})).status_code == 422
        assert (await phone.post(f"{url}/password", json={"password": "first-password", "new_password": "short"})).status_code == 422
        assert (await phone.post(f"{url}/password", json={"password": "first-password", "new_password": "second-password"})).status_code == 200
        assert (await phone.get("/api/movies")).status_code == 200 and (await tablet.get("/api/movies")).status_code == 401
        assert (await sign_in(tablet, "dana", "first-password")).status_code == 401
        # someone else sets it, with their own password
        assert (await admin.post(f"{url}/password", json={"password": "second-password", "new_password": "third-password"})).status_code == 422
        assert (await admin.post(f"{url}/password", json={"password": PW, "new_password": "third-password"})).status_code == 200
        assert (await phone.get("/api/movies")).status_code == 401 and (await admin.get("/api/movies")).status_code == 200
        assert (await sign_in(phone, "dana", "third-password")).status_code == 200

        assert (await admin.delete(f"/api/auth/users/{me['id']}")).status_code == 409  # not yourself
        assert (await admin.delete(url)).status_code == 200
        assert (await phone.get("/api/movies")).status_code == 401
        assert (await sign_in(phone, "dana", "third-password")).status_code == 401
        assert (await admin.delete(url)).status_code == 404
    assert [u["username"] for u in (await admin.get("/api/auth/users")).json()] == ["admin"]


async def test_only_people_manage_people(admin, services):
    key = {"X-Api-Key": services.store["api_key"]}
    await services.store.update({"auth_enabled": True})
    async with browser(admin) as other:
        new = {"username": "dana", "password": "first-password"}
        assert (await other.get("/api/auth/users")).status_code == 401
        assert (await other.delete("/api/auth/users/1")).status_code == 401
        assert (await other.get("/api/auth/users", headers=key)).status_code == 403
        assert (await other.post("/api/auth/users", json=new, headers=key)).status_code == 403
        await services.store.update({"auth_enabled": False})  # open to all, but nobody can leave an account behind
        assert (await other.post("/api/auth/users", json=new)).status_code == 403


async def test_unlock_one_of_several(admin, sessionmaker_, monkeypatch, capsys):
    await admin.post("/api/auth/users", json={"username": "dana", "password": PW})
    async with sessionmaker_() as s:
        file = (await s.connection()).engine.url.database
    monkeypatch.setattr(unlock, "_db_file", lambda _s: __import__("pathlib").Path(file))
    with sqlite3.connect(file) as db:
        db.execute("UPDATE users SET totp_on = 1")
    assert unlock.main() == 1 and "admin, dana" in capsys.readouterr().out
    assert unlock.main("Dana") == 0 and "off for dana" in capsys.readouterr().out
    with sqlite3.connect(file) as db:
        assert db.execute("SELECT username, totp_on FROM users ORDER BY id").fetchall() == [("admin", 1), ("dana", 0)]
