"""The note that a newer version is out."""
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import yaml
from sqlalchemy import select

from app import __version__
from app.config import get_settings, redact
from app.models import LogEntry, Setting
from app.services import backup, updates

HOOK = "https://nas.test:9443/api/stacks/webhooks/0b9e1f6a-3c1d-4d0e-9d58-2f1f6a7f0c11"


def _http(text="", status=200):
    seen = []

    def answer(request):
        seen.append(request)
        return httpx.Response(status, text=text)

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    client.seen = seen
    return client


@pytest.mark.parametrize("found,than,yes", [
    ("3.10.0", "3.9.9", True), ("3.3.0", "3.3.0", False), ("3.2.9", "3.3.0", False), ("4.0.0", "3.9.0", True), ("", "3.0.0", False),
])
def test_which_version_is_newer(found, than, yes):
    assert updates.newer(found, than) is yes


async def test_says_it_once_and_can_be_switched_off(services, client, sessionmaker_):
    http = _http('__version__ = "99.1.0"\n')
    services.updater.http = http
    assert await services.updater.look() == "Version 99.1.0 is out"
    await services.updater.look()
    async with sessionmaker_() as s:
        notes = [e.title for e in (await s.execute(select(LogEntry))).scalars() if "99.1.0" in e.title]
    assert len(notes) == 1
    assert "transarr" not in http.seen[0].headers["user-agent"].lower() and not http.seen[0].url.query  # nothing about this install
    assert (await client.get("/api/status")).json()["update"] == "99.1.0"
    await services.store.update({"update_check": False})
    assert (await client.get("/api/status")).json()["update"] is None


async def test_look_now(services, client):
    services.updater.http = _http('__version__ = "99.2.0"\n')
    await services.store.update({"update_check": False})  # looking by itself is off; asking still works
    assert (await client.post("/api/updates/check")).json() == {"version": __version__, "update": "99.2.0", "ready": None}
    services.updater.http = _http(f'__version__ = "{__version__}"')
    assert (await client.post("/api/updates/check")).json()["update"] is None
    services.updater.http = _http(status=503)
    r = await client.post("/api/updates/check")
    assert r.status_code == 502 and "did not answer" in r.json()["detail"]


async def test_nothing_new_or_no_answer(services, client, sessionmaker_):
    assert "newest" in await _daily(services, _http(f'__version__ = "{__version__}"'))
    assert "did not answer" in await _daily(services, _http(status=503))
    assert "could not be read" in await _daily(services, _http("<html>"))
    assert (await client.get("/api/status")).json()["update"] is None


async def _daily(services, http):
    services.updater.http = http
    return await services.updater.look()


class World:
    """GitHub, its image store and Portainer."""

    def __init__(self, version="99.0.0", built=True, latest=True, hook=204):
        self.version, self.built, self.latest, self.hook, self.calls = version, built, latest, hook, []
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self.answer))

    def answer(self, r):
        self.calls.append((r.method, r.url.host, r.url.path))
        if r.url.host == "raw.githubusercontent.com":
            return httpx.Response(200, text=f'__version__ = "{self.version}"')
        if r.url.host == "ghcr.io":
            if r.url.path == "/token":
                return httpx.Response(200, json={"token": "t"})
            new = r.url.path.endswith(self.version)
            if new and not self.built:
                return httpx.Response(404)
            return httpx.Response(200, headers={"docker-content-digest": "sha256:new" if new or self.latest else "sha256:old"})
        if r.url.path == "/api/system/status":
            return httpx.Response(200, json={"Version": "2.45.6"})
        if isinstance(self.hook, Exception):
            raise self.hook
        return httpx.Response(self.hook)

    @property
    def asked(self):
        return [c for c in self.calls if c[0] == "POST"]


@pytest.fixture
async def ready(services):
    async def nothing():
        pass

    async def use(real_backup=False, **kw):
        if not real_backup:  # backups are named by the second, too slow for these
            services.updater.make_backup = nothing
        w = World(**kw)
        services.updater.http = w.client
        await services.store.update({"update_hook": HOOK})
        return w
    yield use
    await services.updater.stop()


def _backups():
    return [i for i in backup.listing(get_settings()) if i.kind == "before-update"]


async def _titles(sessionmaker_, failure=False):
    async with sessionmaker_() as s:
        return [e.title for e in (await s.execute(select(LogEntry))).scalars() if not failure or (e.failure and not e.resolved)]


async def test_update_now_backs_up_asks_portainer_and_notes_the_new_version(services, client, sessionmaker_, ready, monkeypatch):
    w = await ready(real_backup=True)
    assert (await client.post("/api/updates/check")).json()["ready"] is True
    r = await client.post("/api/updates/start")
    assert r.status_code == 202 and r.json() == {"updating": "99.0.0"}
    assert w.asked == [("POST", "nas.test", HOOK.split(":9443")[1])] and len(_backups()) == 1
    assert (await client.get("/api/status")).json()["updating"] == "99.0.0"
    again = await client.post("/api/updates/start")
    assert again.status_code == 409 and len(w.asked) == 1  # pressing twice asks once
    monkeypatch.setattr(updates, "newer", lambda found, than="99.0.0": False)  # the new version starts
    await services.updater.settle()
    s = (await client.get("/api/status")).json()
    assert s["updating"] is None and s["update_problem"] is None
    assert any("was updated to" in t for t in await _titles(sessionmaker_))


@pytest.mark.parametrize("built,latest", [(False, True), (True, False)])
async def test_waits_until_the_image_is_there(services, client, ready, built, latest):
    w = await ready(built=built, latest=latest)
    assert (await client.post("/api/updates/check")).json()["ready"] is False
    r = await client.post("/api/updates/start")
    assert r.status_code == 409 and "still building" in r.json()["detail"] and not w.asked


@pytest.mark.parametrize("answer,says", [(404, "Copy it again"), (409, "right now"), (500, "error 500"), (httpx.ConnectError("no"), "did not answer")])
async def test_portainer_says_no(services, client, ready, answer, says):
    await ready(hook=answer)
    r = await client.post("/api/updates/start")
    assert r.status_code == 502 and says in r.json()["detail"]
    assert services.store["update_pending"] == ""  # it can be tried again


async def test_a_portainer_that_answers_only_when_done_counts_as_asked(services, ready):
    await ready(hook=httpx.ReadTimeout("still busy"))
    assert await services.updater.start() == "99.0.0" and services.store["update_pending"] == "99.0.0"


async def test_no_backup_no_update(services, client, ready, monkeypatch):
    w = await ready()

    async def full():
        raise OSError("disk full")
    monkeypatch.setattr(services.updater, "make_backup", full)
    r = await client.post("/api/updates/start")
    assert r.status_code == 502 and "nothing was changed" in r.json()["detail"] and not w.asked


async def test_an_update_that_never_arrives_is_said_and_not_repeated_by_itself(services, client, sessionmaker_, ready, monkeypatch):
    w = await ready()
    monkeypatch.setattr(updates.Updater, "WAIT", 0)
    await services.updater.start()
    await services.updater._watch
    s = (await client.get("/api/status")).json()
    assert s["updating"] is None and "Pull and redeploy" in s["update_problem"]
    assert await _titles(sessionmaker_, failure=True) == ["The update to 99.0.0 did not work"]
    await services.store.update({"update_auto": True})
    assert await services.updater.look() == "Version 99.0.0 is out" and len(w.asked) == 1
    # the same after a start that is still the old version, and by hand it is allowed again
    await services.store.update({"update_pending": "99.0.0", "update_problem": ""})
    await services.updater.settle()
    assert "still" in services.store["update_problem"]
    await services.updater.start()
    assert len(w.asked) == 2


async def test_by_itself_only_when_switched_on(services, ready):
    w = await ready()
    assert await services.updater.look() == "Version 99.0.0 is out" and not w.asked
    await services.store.update({"update_auto": True})
    assert await services.updater.look() == "Updating to 99.0.0" and len(w.asked) == 1


async def test_the_link_is_checked_kept_secret_and_only_ever_a_portainer_one(services, client, sessionmaker_):
    services.updater.http = World().client
    for bad in ("https://nas.test/anything", HOOK + "/more", HOOK + "?x=1", "ftp://" + HOOK[8:], "https://evil.test/#" + HOOK, "https://u:p@" + HOOK[8:]):
        assert (await client.post("/api/updates/link", json={"link": bad})).status_code == 422
        assert (await client.patch("/api/settings", json={"update_hook": bad})).status_code == 422
    assert (await client.post("/api/updates/link", json={"link": HOOK})).status_code == 200
    shown = (await client.get("/api/settings")).json()["update_hook"]
    assert shown["set"] and HOOK not in str(shown)
    async with sessionmaker_() as s:
        assert "webhooks" not in (await s.get(Setting, "update_hook")).value
    assert HOOK not in redact(f"POST {HOOK} failed")
    services.updater.http = _http("hello")
    r = await client.post("/api/updates/link", json={"link": HOOK})
    assert r.status_code == 502 and "isn't Portainer" in r.json()["detail"]


def test_the_portainer_file_only_differs_in_its_network():
    here = Path(__file__).parents[2]
    main, own = (yaml.safe_load((here / f).read_text(encoding="utf-8"))["services"]["transarr"] for f in ("docker-compose.yml", "docker-compose.portainer.yml"))
    assert own.pop("networks") == ["shared"] and main.pop("build") == "."
    assert [v.rsplit(":", 1)[1] for v in main.pop("volumes")] == [v.rsplit(":", 1)[1] for v in own.pop("volumes")] == ["/config", "/media"]
    assert main == own


@pytest.mark.parametrize("url,home", [("https://192.168.50.8:9443/x", True), ("https://nas:9443/x", True), ("https://nas.local/x", True),
                                      ("https://[::1]:9443/x", True), ("https://portainer.example.com/x", False), ("https://8.8.8.8/x", False)])
def test_its_own_certificate_is_only_accepted_at_home(url, home):
    assert updates.at_home(url) is home


async def _looked(services):
    while services.tasks.is_running("updates"):
        await asyncio.sleep(0.01)


async def test_opening_the_app_looks_but_not_every_time(services, client, ready):
    w = await ready()
    assert (await client.post("/api/updates/opened")).json() == {"looking": True}
    await _looked(services)
    assert (await client.get("/api/status")).json()["update"] == "99.0.0" and not w.asked  # it is not installed
    assert (await client.post("/api/updates/opened")).json() == {"looking": False}  # just did
    services.tasks._last["updates"] -= timedelta(minutes=6)
    await services.store.update({"update_check": False})
    assert (await client.post("/api/updates/opened")).json() == {"looking": False}
    await services.store.update({"update_check": True, "update_auto": True})
    assert (await client.post("/api/updates/opened")).json() == {"looking": True}
    await _looked(services)
    assert len(w.asked) == 1 and (await client.get("/api/status")).json()["updating"] == "99.0.0"


async def test_and_every_24_hours_after_the_last_look(services, ready):
    await ready()
    t = services.tasks
    t._compute_next()
    assert t._next["updates"] <= datetime.now(timezone.utc)  # it never looked: now
    t.run_now("updates")
    await _looked(services)
    in_a_day = datetime.now(timezone.utc) + timedelta(hours=24)
    assert abs(t._next["updates"] - in_a_day) < timedelta(minutes=1)
    t._last.clear()  # after a restart it still knows
    await t._remember()
    t._compute_next()
    assert abs(t._next["updates"] - in_a_day) < timedelta(minutes=1)
