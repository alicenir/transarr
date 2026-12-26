"""A forgotten password: the code reaches only the server's owner, works once, and tells strangers nothing."""
import re
import time

import pytest

from app.services import auth, forgot, twofactor

from .test_notify import _calls, _setup

PW, NEW = "correct horse", "battery staple"


@pytest.fixture
async def file(client, services, tmp_path, monkeypatch):
    forgot._open.clear()
    auth._tries.clear()
    monkeypatch.setattr(forgot, "_file", lambda: tmp_path / forgot.FILE)
    await client.post("/api/auth/users", json={"username": "admin", "password": PW})
    await client.post("/api/auth/login", json={"username": "admin", "password": PW})
    await client.patch("/api/settings", json={"auth_enabled": True})
    return tmp_path / forgot.FILE


def code_in(text: str) -> str:
    return re.search(r"admin: (\S+)", text)[1]


async def ask(client, name="admin"):
    r = await client.post("/api/auth/forgot", json={"username": name})
    assert r.status_code == 200
    return r.json()


async def finish(client, code, password=NEW, name="admin"):
    return await client.post("/api/auth/forgot/finish", json={"username": name, "code": code, "new_password": password})


async def test_new_password_with_the_code_from_the_file(client, services, world, file):
    assert await ask(client, "nobody") == {"file": "password-reset.txt", "by_message": False}
    assert not file.exists()
    assert await ask(client, " Admin") == {"file": "password-reset.txt", "by_message": False}  # the same answer
    code = code_in(file.read_text("utf-8"))
    await ask(client)
    assert code_in(file.read_text("utf-8")) == code  # asking again changes nothing
    assert not world.sent

    assert (await finish(client, "aaaaa-aaaaa")).status_code == 422
    assert (await finish(client, "\u05d0\u05d1")).status_code == 422
    assert (await finish(client, code, name="nobody")).status_code == 422
    assert (await finish(client, code, "short")).status_code == 422
    assert (await client.get("/api/movies")).status_code == 200
    assert (await finish(client, code.upper().replace("-", " "))).status_code == 200
    assert not file.exists()
    assert (await client.get("/api/movies")).status_code == 401  # signed out everywhere
    assert (await finish(client, code)).status_code == 422  # once only
    assert (await client.post("/api/auth/login", json={"username": "admin", "password": PW})).status_code == 401
    assert (await client.post("/api/auth/login", json={"username": "admin", "password": NEW})).status_code == 200


async def test_code_ends(client, services, file, monkeypatch):
    await ask(client)
    code = code_in(file.read_text("utf-8"))
    later = time.time() + 16 * 60
    monkeypatch.setattr(forgot.time, "time", lambda: later)
    assert (await finish(client, code)).status_code == 422
    assert not file.exists()
    monkeypatch.undo()


async def test_code_ends_with_another_change(client, services, file):
    await ask(client)
    code = code_in(file.read_text("utf-8"))
    me = (await client.get("/api/auth/users")).json()[0]["id"]
    assert (await client.post(f"/api/auth/users/{me}/password", json={"password": PW, "new_password": NEW})).status_code == 200
    assert not file.exists() and (await finish(client, code)).status_code == 422
    await services.store.update({"auth_enabled": False})
    await ask(client)
    assert not file.exists()  # nobody signs in when the login is off


async def test_by_message_only_when_switched_on(client, services, world, file):
    await _setup(services)
    assert (await ask(client))["by_message"] is False
    await services.notifier.drain()
    assert not world.sent
    forgot._open.clear()
    await services.store.update({"reset_by_message": True})
    assert (await ask(client, "nobody"))["by_message"] is True  # still tells nothing
    await services.notifier.drain()
    assert not world.sent
    await ask(client)
    await ask(client)
    await services.notifier.drain()
    [(_, telegram)], [(_, discord)] = _calls(world, "api.telegram.org"), _calls(world, "discord.com")
    code = code_in(file.read_text("utf-8"))
    assert code in telegram and code in discord and "admin" in telegram


async def test_second_step_stays(client, services, file):
    secret = (await client.post("/api/auth/two-factor/start", json={"password": PW})).json()["secret"]
    now = int(time.time()) // 30
    assert (await client.post("/api/auth/two-factor/on", json={"code": twofactor.code_at(secret, now)})).status_code == 200
    await ask(client)
    assert (await finish(client, code_in(file.read_text("utf-8")))).status_code == 200
    r = await client.post("/api/auth/login", json={"username": "admin", "password": NEW})
    assert r.json() == {"ok": False, "two_factor": True}
