import os
import tempfile
from pathlib import Path

import pytest

# Isolate config/DB before any app module reads settings.
_TMP = Path(tempfile.mkdtemp(prefix="transarr-test-"))
os.environ["TRANSARR_CONFIG_DIR"] = str(_TMP / "config")
os.environ["TRANSARR_MEDIA_DIR"] = str(_TMP / "media")
os.environ.pop("TRANSARR_SECRET_KEY", None)

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES


@pytest.fixture
async def db_session(tmp_path):
    from app import db as dbmod

    engine = dbmod.make_engine(f"sqlite+aiosqlite:///{(tmp_path / 't.db').as_posix()}")
    dbmod.set_engine(engine)
    await dbmod.init_db()
    async with dbmod.session_factory()() as s:
        yield s
    await engine.dispose()


# ---------------------------------------------------------------------------- v2 fixtures
import json as _json  # noqa: E402

import httpx  # noqa: E402

HE_WORDS = "זהו תרגום עברי של השורה מספר"


def he_line(i: int) -> str:
    return f"{HE_WORDS} {i}"


class FakeWorld:
    """Mock Radarr + Sonarr + an OpenAI-compatible LLM behind one httpx.MockTransport."""

    def __init__(self):
        self.movies: list[dict] = []
        self.series: list[dict] = []
        self.episodes: dict[int, list[dict]] = {}
        self.files: dict[int, list[dict]] = {}
        self.llm_calls: list[dict] = []
        self.llm_mode = "good"  # good | english | down | refused
        self.systems: list[str] = []  # system prompts, one per call
        self.scripts: list[str] = []  # subtitles sent for reading
        self.notes: dict = {"summary": "Two people test a film.", "characters": [], "terms": [], "scenes": []}
        self.said: dict[int, dict] = {}  # line id -> {"by":…, "to":…, "unsure":…}
        self.fix = "שורה קצרה"
        self.tokens = (100, 50)
        self.commands: list[tuple[str, dict]] = []
        self.scans: list[tuple[str, str, dict]] = []  # Plex, Jellyfin and Emby rescans
        self.sent: list[tuple[str, str, str]] = []  # (host, path, body) of Telegram and Discord calls
        self.chat_answers: list[tuple[int, dict]] = []  # Telegram answers to give first, before "ok"
        self.updates: list[dict] = []
        self.extra: dict = {}  # host -> handler, for servers a single test needs

    def add_movie(self, mid: int, title: str, path: str | None, year: int = 2020, monitored: bool = True, added="2020-01-01T00:00:00Z"):
        m = {"id": mid, "title": title, "sortTitle": title.lower(), "year": year, "monitored": monitored,
             "hasFile": path is not None, "added": added,
             "images": [{"coverType": "poster", "remoteUrl": f"http://img/{mid}.jpg"}]}
        if path:
            m["movieFile"] = {"path": path, "dateAdded": added}
        self.movies.append(m)

    def add_series(self, sid: int, title: str, path: str, episodes: list[tuple[int, int, str | None]], added="2020-01-01T00:00:00Z"):
        self.series.append({"id": sid, "title": title, "sortTitle": title.lower(), "year": 2019, "monitored": True,
                            "path": path, "added": added, "seasons": [{"seasonNumber": s, "monitored": True}
                                                                      for s in sorted({e[0] for e in episodes})]})
        eps, files = [], []
        for n, (season, number, fpath) in enumerate(episodes, start=1):
            eid = sid * 1000 + n
            fid = eid if fpath else 0
            eps.append({"id": eid, "seriesId": sid, "seasonNumber": season, "episodeNumber": number,
                        "title": f"Ep {number}", "airDate": "2020-01-01", "monitored": True,
                        "hasFile": fpath is not None, "episodeFileId": fid})
            if fpath:
                files.append({"id": fid, "path": fpath, "dateAdded": added})
        self.episodes[sid], self.files[sid] = eps, files

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        host = req.url.host
        if host in self.extra:
            return self.extra[host](req)
        if host == "llm.test":
            return self._llm(req)
        if host == "img":
            return httpx.Response(200, content=b"\xff\xd8poster", headers={"content-type": "image/jpeg"})
        if host in ("api.telegram.org", "discord.com"):
            if path.endswith("/getUpdates"):
                return httpx.Response(200, json={"ok": True, "result": self.updates})
            self.sent.append((host, path, req.content.decode("utf-8", "replace")))
            if self.chat_answers:
                status, body = self.chat_answers.pop(0)
                return httpx.Response(status, json=body)
            return httpx.Response(200, json={"ok": True})
        if host == "plex.test":
            if req.headers.get("X-Plex-Token") != "plex-token":
                return httpx.Response(401)
            if path == "/":
                return httpx.Response(200, json={"MediaContainer": {"version": "1.41.3", "friendlyName": "NAS"}})
            if path == "/library/sections":
                return httpx.Response(200, json={"MediaContainer": {"Directory": [
                    {"key": "1", "type": "movie", "title": "Movies", "Location": [{"path": "/data/movies"}]},
                    {"key": "2", "type": "show", "title": "TV", "Location": [{"path": "/data/tv"}]},
                    {"key": "3", "type": "artist", "title": "Music", "Location": [{"path": "/data/music"}]}]}})
            self.scans.append((host, path, dict(req.url.params)))
            return httpx.Response(200)
        if host == "jf.test":
            if 'Token="jf-key"' not in req.headers.get("Authorization", ""):
                return httpx.Response(401)
            if path == "/System/Info":
                return httpx.Response(200, json={"Version": "10.10.7", "ServerName": "NAS"})
            if path == "/Library/VirtualFolders":
                return httpx.Response(200, json=[{"Name": "Movies", "CollectionType": "movies", "ItemId": "m1", "Locations": ["/movies"]},
                                                 {"Name": "Shows", "CollectionType": "tvshows", "ItemId": "s1", "Locations": ["/tv"]}])
            self.scans.append((host, path, _json.loads(req.content)))
            return httpx.Response(204)
        if host == "emby.test":
            if req.headers.get("X-Emby-Token") != "emby-key" or "Authorization" in req.headers:
                return httpx.Response(401)
            if path == "/emby/System/Info":
                return httpx.Response(200, json={"Version": "4.9.1.80", "ServerName": "NAS"})
            if path == "/emby/Library/VirtualFolders/Query":
                return httpx.Response(200, json={"TotalRecordCount": 1, "Items": [{"Name": "Movies", "CollectionType": "movies", "ItemId": "5", "Locations": ["/movies"]}]})
            if path != "/emby/Library/Media/Updated":
                return httpx.Response(404)
            self.scans.append((host, path, _json.loads(req.content)))
            return httpx.Response(204)
        if req.method == "POST" and path.endswith("/command"):
            self.commands.append((host, _json.loads(req.content)))
            return httpx.Response(201, json={})
        if host == "bazarr.test":
            self.commands.append((host, dict(req.url.params)))
            return httpx.Response(204)
        if path.endswith("/system/status"):
            return httpx.Response(200, json={"version": "5.0", "appName": host.split(".")[0].title()})
        if host == "radarr.test":
            if path.endswith("/rootfolder"):
                return httpx.Response(200, json=[{"path": "/movies"}])
            if path.endswith("/movie"):
                return httpx.Response(200, json=self.movies)
            mid = int(path.rsplit("/", 1)[-1])
            return httpx.Response(200, json=next(m for m in self.movies if m["id"] == mid))
        if host == "sonarr.test":
            if path.endswith("/rootfolder"):
                return httpx.Response(200, json=[{"path": "/tv"}])
            if path.endswith("/series"):
                return httpx.Response(200, json=self.series)
            if "/series/" in path:
                sid = int(path.rsplit("/", 1)[-1])
                return httpx.Response(200, json=next(s for s in self.series if s["id"] == sid))
            sid = int(req.url.params.get("seriesId", 0))
            if path.endswith("/episode"):
                return httpx.Response(200, json=self.episodes.get(sid, []))
            if path.endswith("/episodefile"):
                return httpx.Response(200, json=self.files.get(sid, []))
        return httpx.Response(404, json={"error": f"unmocked {req.method} {req.url}"})

    def _llm(self, req: httpx.Request) -> httpx.Response:
        body = _json.loads(req.content)
        user = body["messages"][-1]["content"]
        self.systems.append(body["messages"][0]["content"])
        payload, end = _json.JSONDecoder().raw_decode(user, user.index("{")) if '"task"' in user else ({}, 0)
        self.llm_calls.append(payload)
        if self.llm_mode == "down":
            return httpx.Response(400, json={"error": "bad key"})
        if self.llm_mode == "refused":
            return httpx.Response(401, json={"error": {"message": "Unauthorized"}})
        ids = [c["id"] for c in payload.get("cues", [])]
        text = (lambda i: he_line(i)) if self.llm_mode == "good" else (lambda i: "Plain English sentence here")
        answer = {"translations": [{"id": i, "text": text(i), **self.said.get(i, {})} for i in ids]}
        if payload.get("task") == "read_story":
            self.scripts.append(user[end:].strip())
            answer = self.notes
        elif payload.get("task") == "fix_line":
            answer = {"text": self.fix}
        content = _json.dumps(answer, ensure_ascii=False)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}],
                                         "usage": {"prompt_tokens": self.tokens[0], "completion_tokens": self.tokens[1]}})


@pytest.fixture
def world() -> FakeWorld:
    return FakeWorld()


@pytest.fixture
async def sessionmaker_(tmp_path):
    from app import db as dbmod

    engine = dbmod.make_engine(f"sqlite+aiosqlite:///{(tmp_path / 'v2.db').as_posix()}")
    dbmod.set_engine(engine)
    await dbmod.init_db()
    yield dbmod.session_factory()
    await engine.dispose()


@pytest.fixture
async def services(sessionmaker_, world, tmp_path):
    """Fully wired services against the fake world; media lives in tmp_path/media."""
    from app.main import build_services
    from app.models import PathMapping, Service
    from app.config import encrypt_secret

    http = httpx.AsyncClient(transport=httpx.MockTransport(world.handler))
    svc = await build_services(sessionmaker_, http)
    svc.library.scan_parallelism = 2
    await svc.store.update({
        "radarr_url": "http://radarr.test", "radarr_api_key": "rk-123456789",
        "sonarr_url": "http://sonarr.test", "sonarr_api_key": "sk-123456789",
        "use_embedded_subtitles": False, "movie_delay_hours": 0, "show_delay_hours": 0,
    })
    media = tmp_path / "media"
    (media / "movies").mkdir(parents=True)
    (media / "tv").mkdir(parents=True)
    async with sessionmaker_() as s:
        s.add(PathMapping(remote_prefix="/movies", local_prefix=str(media / "movies")))
        s.add(PathMapping(remote_prefix="/tv", local_prefix=str(media / "tv")))
        s.add(Service(provider="openai_compat", name="Mock LLM", model="mock-1", base_url="http://llm.test/v1",
                      api_key_enc=encrypt_secret("llm-key-123456"), position=0, rpm_limit=0,
                      cost_per_1m_in=1.0, cost_per_1m_out=2.0))
        await s.commit()
    svc.media = media  # type: ignore[attr-defined]
    yield svc
    await svc.watch.stop()
    await svc.retimer.stop()
    await svc.translator.stop()
    await svc.tasks.stop()
    await svc.notifier.aclose()
    await svc.registry.aclose()
    await http.aclose()


SRT_EN = "".join(
    f"{i}\n00:00:{i * 4:02d},000 --> 00:00:{i * 4 + 2:02d},900\nThis is English sentence number {i} for testing.\n\n"
    for i in range(1, 8)
)


def make_video(folder, name: str, subs: dict[str, str] | None = None):
    """Create <folder>/<name>.mkv and sidecars {suffix: content}, e.g. {'en': SRT_EN, 'he': '...'}."""
    folder.mkdir(parents=True, exist_ok=True)
    video = folder / f"{name}.mkv"
    video.write_bytes(b"\x1aE\xdf\xa3 fake mkv")
    for suffix, content in (subs or {}).items():
        (folder / f"{name}.{suffix}.srt").write_text(content, encoding="utf-8")
    return video


@pytest.fixture
async def client(services):
    from app.main import create_app

    app = create_app()
    app.state.services = services
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


def pytest_terminal_summary(terminalreporter):
    """On GitHub, name the failed tests on the page of the build itself: its log can only be read after signing in."""
    if os.environ.get("GITHUB_ACTIONS"):
        for r in terminalreporter.getreports("failed") + terminalreporter.getreports("error"):
            why = str(getattr(getattr(r.longrepr, "reprcrash", None), "message", ""))[:300].replace("%", "%25").replace("\n", "%0A")
            terminalreporter.write_line(f"::error title={r.nodeid.replace(':', '%3A')}::{why or 'failed'}")
