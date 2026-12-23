"""The note that a newer version is out."""
import httpx
import pytest
from sqlalchemy import select

from app import __version__
from app.models import LogEntry
from app.services import updates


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
    assert await updates.look(sessionmaker_, services.store, http) == "Version 99.1.0 is out"
    await updates.look(sessionmaker_, services.store, http)
    async with sessionmaker_() as s:
        notes = [e.title for e in (await s.execute(select(LogEntry))).scalars() if "99.1.0" in e.title]
    assert len(notes) == 1
    assert "transarr" not in http.seen[0].headers["user-agent"].lower() and not http.seen[0].url.query  # nothing about this install
    assert (await client.get("/api/status")).json()["update"] == "99.1.0"
    await services.store.update({"update_check": False})
    assert (await client.get("/api/status")).json()["update"] is None


async def test_look_now(services, client):
    services.http = _http('__version__ = "99.2.0"\n')
    await services.store.update({"update_check": False})  # the daily look is off; asking still works
    assert (await client.post("/api/updates/check")).json() == {"version": __version__, "update": "99.2.0"}
    services.http = _http(f'__version__ = "{__version__}"')
    assert (await client.post("/api/updates/check")).json()["update"] is None
    services.http = _http(status=503)
    r = await client.post("/api/updates/check")
    assert r.status_code == 502 and "did not answer" in r.json()["detail"]


async def test_nothing_new_or_no_answer(services, client, sessionmaker_):
    assert "newest" in await updates.look(sessionmaker_, services.store, _http(f'__version__ = "{__version__}"'))
    assert "did not answer" in await updates.look(sessionmaker_, services.store, _http(status=503))
    assert "could not be read" in await updates.look(sessionmaker_, services.store, _http("<html>"))
    assert (await client.get("/api/status")).json()["update"] is None
