"""More than one person: adding, changing a password, removing."""
import sqlite3

import httpx
import pytest

from app import unlock
from app.models import User
from app.services import auth, forgot

from .fake_smtp import FakeSmtp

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
        assert (await phone.patch(url, json={"password": "wrong", "new_password": "second-password"})).status_code == 422
        assert (await phone.patch(url, json={"password": "first-password", "new_password": "short"})).status_code == 422
        assert (await phone.patch(url, json={"password": "first-password", "new_password": "second-password"})).status_code == 200
        assert (await phone.get("/api/movies")).status_code == 200 and (await tablet.get("/api/movies")).status_code == 401
        assert (await sign_in(tablet, "dana", "first-password")).status_code == 401
        # someone else sets it, with their own password
        assert (await admin.patch(url, json={"password": "second-password", "new_password": "third-password"})).status_code == 422
        assert (await admin.patch(url, json={"password": PW, "new_password": "third-password"})).status_code == 200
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


async def test_email_addresses(admin):
    url = f"/api/auth/users/{(await admin.get('/api/auth/users')).json()[0]['id']}"
    assert (await admin.patch(url, json={"password": PW, "email": "not one"})).status_code == 422
    assert (await admin.patch(url, json={"password": "wrong", "email": "a@home.test"})).status_code == 422
    assert (await admin.patch(url, json={"password": PW, "email": "a@home.test", "new_password": "short"})).status_code == 422
    assert (await admin.get("/api/auth/users")).json()[0]["email"] is None  # nothing half saved
    assert (await admin.patch(url, json={"password": PW, "email": "A@home.test"})).status_code == 200
    for new in ({"username": "dana", "email": "a@HOME.test"}, {"username": "a@home.test"}, {"username": "da\nna"}):  # taken, taken, trick
        assert (await admin.post("/api/auth/users", json={"password": PW, **new})).status_code == 422
    async with browser(admin) as c:
        assert (await sign_in(c, "a@home.test")).status_code == 200
    assert (await admin.patch(url, json={"password": PW, "email": ""})).status_code == 200
    assert (await admin.get("/api/auth/users")).json()[0]["email"] is None


async def test_registering(admin, services):
    forgot._open.clear()
    dana = {"username": "dana", "password": "first-password", "email": "dana@home.test"}
    async with browser(admin) as c:
        assert (await c.get("/api/auth/state")).json()["can_register"] is False
        assert (await c.post("/api/auth/register", json=dana)).status_code == 403  # off unless somebody switches it on
        await services.store.update({"register_open": True})
        assert (await c.get("/api/auth/state")).json()["can_register"] is True
        assert (await c.post("/api/auth/register", json={**dana, "email": ""})).status_code == 422
        assert (await c.post("/api/auth/register", json={**dana, "username": "Admin"})).status_code == 422
        with FakeSmtp() as post_office:
            await services.store.update(post_office.settings())
            me = (await admin.get("/api/auth/users")).json()[0]["id"]
            await admin.patch(f"/api/auth/users/{me}", json={"password": PW, "email": "admin@home.test"})
            assert (await c.post("/api/auth/register", json=dana)).status_code == 200
            await forgot.drain()
            assert [m["To"] for m in post_office.got] == ["admin@home.test"] and "dana" in post_office.got[0]["Subject"]

            r = await sign_in(c, "dana", "first-password")
            assert r.status_code == 403 and "let you in" in r.json()["detail"] and "set-cookie" not in r.headers
            assert (await sign_in(c, "dana", "wrong")).status_code == 401
            await c.post("/api/auth/forgot", json={"username": "dana"})
            assert not forgot._open  # no way around waiting
            row = (await admin.get("/api/auth/users")).json()[1]
            assert row["waiting"] and row["email"] == "dana@home.test"
            assert (await c.post(f"/api/auth/users/{row['id']}/let-in")).status_code == 401
            assert (await admin.post(f"/api/auth/users/{row['id']}/let-in")).status_code == 200
            await forgot.drain()
            assert post_office.got[-1]["To"] == "dana@home.test" and len(post_office.got) == 2
            assert (await sign_in(c, "dana", "first-password")).status_code == 200
            post_office.shutdown()
        async with services.sessionmaker() as s:
            for i in range(20):
                s.add(User(username=f"x{i}", password_hash="-", waiting=True))
            await s.commit()
        assert (await c.post("/api/auth/register", json={**dana, "username": "eve", "email": "eve@home.test"})).status_code == 409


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
