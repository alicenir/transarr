"""Release notes: every version has them, and people see the right ones."""
import httpx

from app import __version__
from app.services import notes

TEXT = """# Release notes

Some words.

## 99.1.0 (2027-01-02)

- **Big thing:** does a lot
  on two lines.
- Small thing in `a.yml`.

## 99.0.0

- **Only a lead**
"""


def _http(text="", status=200):
    seen = []

    def answer(r):
        seen.append(str(r.url))
        return httpx.Response(status, text=text)
    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    client.seen = seen
    return client


def test_reads_the_file():
    assert notes.parse(TEXT) == [
        {"version": "99.1.0", "date": "2027-01-02", "items": [{"lead": "Big thing:", "text": "does a lot on two lines."}, {"lead": "", "text": "Small thing in a.yml."}]},
        {"version": "99.0.0", "date": None, "items": [{"lead": "Only a lead", "text": ""}]},
    ]
    assert notes.parse("") == []


def test_every_release_says_what_changed():
    """Fails when the version was raised without notes; the release on GitHub is made from them too."""
    first = notes.ours()[0]
    assert first["version"] == __version__ and first["date"] and first["items"]
    assert all(v["items"] for v in notes.ours())


async def test_notes_of_this_and_of_the_newer_version(services, client, monkeypatch):
    monkeypatch.setattr(notes, "_fetched", {})
    services.updater.http = _http(TEXT)
    r = (await client.get("/api/updates/notes")).json()
    assert r["coming"] == [] and r["notes"][0]["version"] == __version__ and not services.updater.http.seen  # nothing newer: no question
    await services.store.update({"latest_version": "99.1.0"})
    assert [v["version"] for v in (await client.get("/api/updates/notes")).json()["coming"]] == ["99.1.0", "99.0.0"]
    await client.get("/api/updates/notes")
    assert len(services.updater.http.seen) == 1  # asked once
    notes._fetched.clear()
    services.updater.http = _http(status=500)
    r = await client.get("/api/updates/notes")
    assert r.status_code == 200 and r.json()["coming"] == [] and r.json()["notes"]


async def test_the_note_after_an_update_goes_away_once_read(services, client):
    status = lambda: client.get("/api/status")  # noqa: E731
    assert (await status()).json()["whats_new"] is False  # a new install has nothing to compare with
    await services.store.update({"onboarding_done": True, "notes_seen": "3.0.0"})
    assert (await status()).json()["whats_new"] is True
    await client.post("/api/updates/notes/seen")
    assert (await status()).json()["whats_new"] is False
