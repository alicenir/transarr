"""A forgotten password: a temporary one by mail, message or file, that tells strangers nothing and locks nobody out."""
import re
import time

import pytest

from app.services import auth, forgot, twofactor

from .fake_smtp import FakeSmtp
from .test_notify import _calls, _setup

PW, NEW = "correct horse", "battery staple"


@pytest.fixture
async def file(client, services, tmp_path, monkeypatch):
    forgot._open.clear()
    auth._tries.clear()
    monkeypatch.setattr(forgot, "_file", lambda: tmp_path / forgot.FILE)
    await client.post("/api/auth/users", json={"username": "admin", "password": PW, "email": "admin@home.test"})
    await client.post("/api/auth/login", json={"username": "admin", "password": PW})
    await client.patch("/api/settings", json={"auth_enabled": True})
    return tmp_path / forgot.FILE


@pytest.fixture
def post_office():
    with FakeSmtp() as server:
        yield server
        server.shutdown()


def in_file(file) -> str:
    return re.search(r"admin: (\S+)", file.read_text("utf-8"))[1]


async def ask(client, name="admin"):
    r = await client.post("/api/auth/forgot", json={"username": name})
    assert r.status_code == 200
    await forgot.drain()
    return r.json()


async def finish(client, temporary, password=NEW, name="admin"):
    return await client.post("/api/auth/forgot/finish", json={"username": name, "temporary": temporary, "new_password": password})


async def login(client, password, name="admin"):
    return await client.post("/api/auth/login", json={"username": name, "password": password})


async def test_sign_in_with_the_temporary_password(client, services, world, file):
    same = {"file": "password-reset.txt", "by_mail": False, "by_message": False}
    assert await ask(client, "nobody") == same
    assert not file.exists()
    assert await ask(client, " Admin") == same
    temporary = in_file(file)
    await ask(client)
    assert in_file(file) == temporary and not world.sent

    assert (await login(client, "aaaaa-aaaaa")).status_code == 401
    assert (await login(client, temporary, "nobody")).status_code == 401
    r = await login(client, temporary.upper())
    assert r.json() == {"ok": False, "new_password": True} and "set-cookie" not in r.headers  # not in yet
    assert (await login(client, PW)).status_code == 200  # the old one still works: nobody can be locked out

    assert (await finish(client, "\u05d0\u05d1")).status_code == 422
    assert (await finish(client, temporary, "short")).status_code == 422
    assert (await finish(client, temporary, temporary)).status_code == 422  # not the temporary one again
    assert (await finish(client, temporary)).status_code == 200
    assert not file.exists()
    assert (await client.get("/api/movies")).status_code == 401  # signed out everywhere
    assert (await finish(client, temporary)).status_code == 422  # once only
    assert (await login(client, temporary)).status_code == 401
    assert (await login(client, PW)).status_code == 401
    assert (await login(client, NEW)).status_code == 200


async def test_by_mail(client, services, file, post_office):
    await services.store.update({**post_office.settings(), "public_url": "http://nas:8787"})
    assert (await ask(client, "nobody"))["by_mail"] is True  # tells nothing
    assert not post_office.got
    assert (await ask(client, "Admin@Home.test"))["by_mail"] is True  # the address is fine too
    [m] = post_office.got
    assert m["To"] == "admin@home.test" and m["From"] == "TransArr <me@home.test>"
    assert in_file(file) in m.get_content() and "http://nas:8787" in m.get_content()
    await ask(client)
    assert len(post_office.got) == 1  # not again right away
    forgot._open[1].sent -= 6 * 60
    await ask(client)
    assert len(post_office.got) == 2 and in_file(file) in post_office.got[1].get_content()  # the same one again
    assert (await login(client, in_file(file), "admin@home.test")).json()["new_password"] is True


async def test_mail_that_does_not_go_out_is_in_the_log(client, services, file, post_office):
    await services.store.update({**post_office.settings(), "mail_password": "old"})
    await ask(client)
    entry = (await client.get("/api/log")).json()
    assert "An email could not be sent" in str(entry) and "app password" in str(entry)
    assert in_file(file) not in str(entry)


async def test_it_ends(client, services, file, monkeypatch):
    await ask(client)
    temporary = in_file(file)
    later = time.time() + 61 * 60
    monkeypatch.setattr(forgot.time, "time", lambda: later)
    assert (await login(client, temporary)).status_code == 401
    assert not file.exists()
    monkeypatch.undo()


async def test_it_ends_with_another_change(client, services, file):
    me = (await client.get("/api/auth/users")).json()[0]["id"]
    for change in ({"email": "other@home.test"}, {"new_password": NEW}):
        await ask(client)
        temporary = in_file(file)
        assert (await client.patch(f"/api/auth/users/{me}", json={"password": PW, **change})).status_code == 200
        assert not file.exists() and (await finish(client, temporary)).status_code == 422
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
    assert in_file(file) in telegram and in_file(file) in discord and "admin" in telegram


async def test_second_step_stays(client, services, file):
    secret = (await client.post("/api/auth/two-factor/start", json={"password": PW})).json()["secret"]
    now = int(time.time()) // 30
    assert (await client.post("/api/auth/two-factor/on", json={"code": twofactor.code_at(secret, now)})).status_code == 200
    await ask(client)
    assert (await finish(client, in_file(file))).status_code == 200
    assert (await login(client, NEW)).json() == {"ok": False, "two_factor": True}
