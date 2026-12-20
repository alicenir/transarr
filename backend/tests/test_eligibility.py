"""Eligibility: the 6 ordered rules (pure), path remapping, mocked Radarr/Sonarr/Bazarr sync,
deduplication, Bazarr post-write scan, REST API and webhooks."""
import json
import shutil
from pathlib import Path

import httpx
import pytest

from app.connectors import probe as probe_mod
from app.connectors.base import PathMapper, lang_names_to_codes
from app.connectors.probe import ProbeResult, SubStream, parse_ffprobe_json
from app.services.eligibility import InstanceFlags, MediaFacts, decide

HE_SRT = "1\n00:00:01,000 --> 00:00:02,000\nשלום עולם, מה שלומכם היום?\n"


# ============================================================================ pure rules
def base_facts(**kw) -> MediaFacts:
    d = dict(file_exists=True, monitored=True, source_sub_path="/m/a.en.srt", bazarr_checked=True, bazarr_wanted_he=True)
    d.update(kw)
    return MediaFacts(**d)


def test_rule1_existing_hebrew_srt_skips():
    assert decide(base_facts(valid_he_sidecar=True), InstanceFlags()).reason_code == "ALREADY_EXISTS_HE_SRT"


def test_rule1_invalid_hebrew_sidecar_needs_review_not_overwritten():
    d = decide(base_facts(invalid_he_sidecar=True), InstanceFlags())
    assert (d.decision, d.reason_code) == ("needs_review", "INVALID_HE_SIDECAR")


def test_rule2_embedded_hebrew_skips_unless_allowed():
    f = base_facts(embedded_he=True)
    assert decide(f, InstanceFlags(allow_embedded_he=False)).reason_code == "EMBEDDED_HEBREW_PRESENT"
    assert decide(f, InstanceFlags(allow_embedded_he=True)).decision == "translate"


def test_rule3_bazarr_wanted_required():
    flags = InstanceFlags(require_bazarr_wanted=True)
    assert decide(base_facts(bazarr_wanted_he=False), flags).reason_code == "NOT_WANTED_IN_BAZARR"
    assert decide(base_facts(bazarr_checked=False, bazarr_wanted_he=False), flags).reason_code == "NOT_WANTED_IN_BAZARR"
    assert decide(base_facts(bazarr_error=True), flags).reason_code == "BAZARR_UNAVAILABLE"
    assert decide(base_facts(bazarr_wanted_he=False), InstanceFlags()).decision == "translate"  # not required


def test_rule4_unmonitored_or_missing():
    assert decide(base_facts(monitored=False), InstanceFlags()).reason_code == "UNMONITORED_OR_MISSING"
    assert decide(base_facts(monitored=False), InstanceFlags(respect_monitored=False)).decision == "translate"
    assert decide(base_facts(file_exists=False), InstanceFlags(respect_monitored=False)).reason_code == "UNMONITORED_OR_MISSING"


def test_rule5_no_source_subs():
    assert decide(base_facts(source_sub_path=None), InstanceFlags()).reason_code == "NO_SOURCE_SUBS"
    d = decide(base_facts(source_sub_path=None, probe_error="ffprobe_timeout"), InstanceFlags())
    assert (d.decision, d.reason_code) == ("needs_review", "PROBE_ERROR")


def test_rule6_translate():
    d = decide(base_facts(), InstanceFlags(require_bazarr_wanted=True))
    assert (d.decision, d.reason_code) == ("translate", "ELIGIBLE")


def test_rule_order_is_deterministic():
    # violates every rule at once: rule 1 must win
    f = MediaFacts(file_exists=False, monitored=False, valid_he_sidecar=True, embedded_he=True, source_sub_path=None)
    assert decide(f, InstanceFlags(require_bazarr_wanted=True)).reason_code == "ALREADY_EXISTS_HE_SRT"
    f.valid_he_sidecar = False
    assert decide(f, InstanceFlags(require_bazarr_wanted=True)).reason_code == "EMBEDDED_HEBREW_PRESENT"
    f.embedded_he = False
    assert decide(f, InstanceFlags(require_bazarr_wanted=True)).reason_code == "NOT_WANTED_IN_BAZARR"
    assert decide(f, InstanceFlags()).reason_code == "UNMONITORED_OR_MISSING"
    f.file_exists, f.monitored = True, True
    assert decide(f, InstanceFlags()).reason_code == "NO_SOURCE_SUBS"


def test_force_override_bypasses_gates_but_not_missing_source():
    f = base_facts(valid_he_sidecar=True, embedded_he=True, monitored=False, bazarr_wanted_he=False)
    d = decide(f, InstanceFlags(require_bazarr_wanted=True), force_override=True)
    assert (d.decision, d.reason_code) == ("translate", "FORCED_OVERRIDE")
    assert decide(base_facts(source_sub_path=None), InstanceFlags(), True).reason_code == "NO_SOURCE_SUBS"
    assert decide(base_facts(file_exists=False), InstanceFlags(), True).reason_code == "UNMONITORED_OR_MISSING"


# ============================================================================ helpers
@pytest.mark.parametrize(
    "src,dst,remote,expected",
    [
        ("/movies", "/media/movies", "/movies/A/A.mkv", "/media/movies/A/A.mkv"),
        ("/movies/", "/media/movies/", "/movies/A/A.mkv", "/media/movies/A/A.mkv"),
        ("/movies", "/media/movies", "/movies2/A.mkv", "/movies2/A.mkv"),  # segment boundary
        ("D:\\Movies\\", "/media/movies", "d:\\movies\\A\\A.mkv", "/media/movies/A/A.mkv"),
        ("/", "/media", "/tv/S/e.mkv", "/media/tv/S/e.mkv"),
        (None, None, "/tv//S/e.mkv", "/tv/S/e.mkv"),
    ],
)
def test_path_mapper(src, dst, remote, expected):
    assert PathMapper(src, dst).map(remote) == expected


def test_lang_normalisation():
    assert lang_names_to_codes("English / Hebrew") == ["en", "he"]
    assert lang_names_to_codes("heb/iw/he-IL") == ["he"]


def test_ffprobe_json_parsing():
    data = {"streams": [
        {"index": 1, "codec_type": "audio", "tags": {"language": "eng"}},
        {"index": 2, "codec_type": "subtitle", "codec_name": "subrip", "tags": {"language": "eng", "title": "English SDH"}},
        {"index": 3, "codec_type": "subtitle", "codec_name": "subrip", "tags": {"language": "eng"}},
        {"index": 4, "codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle", "tags": {"language": "heb"}},
        {"index": 5, "codec_type": "subtitle", "codec_name": "subrip", "tags": {"language": "eng"}, "disposition": {"forced": 1}},
    ]}
    pr = parse_ffprobe_json(data)
    assert pr.audio_langs == ["en"]
    assert pr.has_embedded_hebrew
    assert pr.best_text_source().index == 3  # full English beats SDH and forced; PGS never chosen


# ============================================================================ mocked *arr
class FakeArr:
    """One MockTransport routing radarr.local / sonarr.local / bazarr.local."""

    def __init__(self, movies, wanted_movies=(), wanted_eps=(), sonarr=None):
        self.movies = {m["id"]: m for m in movies}
        self.wanted_movies = list(wanted_movies)
        self.wanted_eps = list(wanted_eps)
        self.sonarr = sonarr or {}
        self.calls: list[tuple[str, str, dict]] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        host, path, q = req.url.host, req.url.path, dict(req.url.params)
        self.calls.append((req.method, f"{host}{path}", q))
        if host == "radarr.local":
            assert req.headers["x-api-key"] == "radarr-key-123456"
            if path == "/api/v3/system/status":
                return httpx.Response(200, json={"version": "5.0"})
            if path == "/api/v3/movie":
                return httpx.Response(200, json=list(self.movies.values()))
            if path.startswith("/api/v3/movie/"):
                return httpx.Response(200, json=self.movies[int(path.rsplit("/", 1)[1])])
        if host == "bazarr.local":
            assert req.headers["x-api-key"] == "bazarr-key-123456"
            if path == "/api/movies/wanted":
                return httpx.Response(200, json={"data": [
                    {"radarrId": i, "missing_subtitles": [{"code2": "he", "code3": "heb", "name": "Hebrew"}]} for i in self.wanted_movies
                ] + [{"radarrId": 999, "missing_subtitles": [{"code2": "fr"}]}]})
            if path == "/api/episodes/wanted":
                return httpx.Response(200, json={"data": [
                    {"sonarrEpisodeId": i, "missing_subtitles": ["iw"]} for i in self.wanted_eps]})
            if req.method == "PATCH":
                return httpx.Response(204)
        if host == "sonarr.local":
            s = self.sonarr
            if path == "/api/v3/series":
                return httpx.Response(200, json=[s["series"]])
            if path.startswith("/api/v3/series/"):
                return httpx.Response(200, json=s["series"])
            if path == "/api/v3/episode":
                return httpx.Response(200, json=s["episodes"])
            if path.startswith("/api/v3/episode/"):
                eid = int(path.rsplit("/", 1)[1])
                return httpx.Response(200, json=next(e for e in s["episodes"] if e["id"] == eid))
            if path == "/api/v3/episodefile":
                return httpx.Response(200, json=s["files"])
        return httpx.Response(404)


def movie(mid, folder, monitored=True, has_file=True, subs_info=""):
    return {"id": mid, "title": folder, "year": 2020, "tmdbId": 1000 + mid, "monitored": monitored, "hasFile": has_file,
            "movieFile": {"path": f"/movies/{folder}/{folder}.mkv",
                          "mediaInfo": {"audioLanguages": "English", "subtitles": subs_info}} if has_file else None}


@pytest.fixture
def library(tmp_path, fixtures_dir, monkeypatch):
    """Six movies on disk, one per rule. Returns (media_root, movies)."""
    from app.config import get_settings

    root = tmp_path / "media" / "movies"
    monkeypatch.setattr(get_settings(), "media_dir", tmp_path / "media")

    def mk(folder, subs=()):
        d = root / folder
        d.mkdir(parents=True)
        (d / f"{folder}.mkv").write_bytes(b"\0" * 64)
        for name, content in subs:
            (d / name).write_text(content, encoding="utf-8")

    en = (fixtures_dir / "mixed.en.srt").read_text(encoding="utf-8")
    mk("HasHebrew", [("HasHebrew.he.srt", HE_SRT), ("HasHebrew.en.srt", en)])
    mk("EmbeddedHe", [("EmbeddedHe.en.srt", en)])
    mk("NotWanted", [("NotWanted.en.srt", en)])
    mk("Unmonitored", [("Unmonitored.en.srt", en)])
    mk("NoSubs")
    mk("Eligible", [("Eligible.en.srt", en)])
    movies = [
        movie(1, "HasHebrew", monitored=False),  # also unmonitored -> rule 1 still wins
        movie(2, "EmbeddedHe"),
        movie(3, "NotWanted"),
        movie(4, "Unmonitored", monitored=False),
        movie(5, "NoSubs"),
        movie(6, "Eligible"),
        movie(7, "Missing", has_file=False),
    ]

    async def fake_probe(path, cache=None):
        if Path(path).stem == "EmbeddedHe":
            return ProbeResult(audio_langs=["en"], subtitles=[SubStream(3, "subrip", "he")])
        return ProbeResult(audio_langs=["en"], subtitles=[SubStream(2, "hdmv_pgs_subtitle", "en")])  # image-only

    monkeypatch.setattr(probe_mod, "probe", fake_probe)
    return root, movies


async def _setup(db_session, root, fake, require_bazarr=True, http=None):
    from app import db as dbmod
    from app.config import encrypt_secret
    from app.models import ArrInstance
    from app.services.eligibility import EligibilityService

    radarr = ArrInstance(name="Radarr", kind="radarr", base_url="http://radarr.local", api_key_enc=encrypt_secret("radarr-key-123456"),
                         path_from="/movies/", path_to=str(root), require_bazarr_wanted=require_bazarr)
    bazarr = ArrInstance(name="Bazarr", kind="bazarr", base_url="http://bazarr.local", api_key_enc=encrypt_secret("bazarr-key-123456"))
    db_session.add_all([radarr, bazarr])
    await db_session.commit()
    queued = []

    async def create_and_enqueue(session, source, external_id, video):
        from app.services.worker import create_job

        job, created = await create_job(session, source, output_path=None)
        if created:
            queued.append((job.id, source, external_id))
        return job.id

    http = http or httpx.AsyncClient(transport=httpx.MockTransport(fake))
    svc = EligibilityService(dbmod.session_factory(), create_and_enqueue, http=http)
    return svc, radarr, queued


async def test_radarr_sync_dry_run_covers_all_six_rules(db_session, library):
    from sqlalchemy import func, select

    from app.models import Job, MediaEligibility

    root, movies = library
    fake = FakeArr(movies, wanted_movies=[1, 2, 4, 5, 6, 7])  # NotWanted(3) absent
    svc, radarr, queued = await _setup(db_session, root, fake)
    run = await svc.sync_instance(radarr.id, dry_run=True)
    summary = json.loads(run.summary_json)
    by_title = {i["title"].split(" (")[0]: i["reason"] for i in summary["items"]}
    assert by_title == {
        "HasHebrew": "ALREADY_EXISTS_HE_SRT",
        "EmbeddedHe": "EMBEDDED_HEBREW_PRESENT",
        "NotWanted": "NOT_WANTED_IN_BAZARR",
        "Unmonitored": "UNMONITORED_OR_MISSING",
        "Missing": "UNMONITORED_OR_MISSING",
        "NoSubs": "NO_SOURCE_SUBS",
        "Eligible": "ELIGIBLE",
    }
    assert (run.items_checked, run.queued_count, run.skipped_count, run.error_count) == (7, 1, 6, 0)
    # dry run: nothing persisted, nothing queued
    assert queued == []
    assert (await db_session.execute(select(func.count()).select_from(MediaEligibility))).scalar() == 0
    assert (await db_session.execute(select(func.count()).select_from(Job))).scalar() == 0


async def test_radarr_sync_real_persists_queues_and_dedupes(db_session, library):
    from sqlalchemy import select

    from app.models import MediaEligibility

    root, movies = library
    fake = FakeArr(movies, wanted_movies=[1, 2, 3, 4, 5, 6, 7])
    svc, radarr, queued = await _setup(db_session, root, fake)
    run = await svc.sync_instance(radarr.id, trigger="manual", dry_run=False)
    assert run.queued_count == 2  # NotWanted is now wanted -> Eligible + NotWanted
    titles = sorted(Path(src).name for _, src, _ in queued)
    assert titles == ["Eligible.en.srt", "NotWanted.en.srt"]
    assert queued[0][2].startswith("tmdb:")
    row = (await db_session.execute(select(MediaEligibility).where(MediaEligibility.arr_item_id == 6))).scalar_one()
    assert row.decision == "translate" and row.job_id is not None
    assert row.file_path == str(root / "Eligible" / "Eligible.mkv").replace("\\", "/")
    assert row.target_he_path.endswith("Eligible.he.srt")

    # second sync: same decisions, but the active job is reused (deduplicated)
    await svc.sync_instance(radarr.id, dry_run=False)
    assert len(queued) == 2
    row2 = (await db_session.execute(select(MediaEligibility).where(MediaEligibility.arr_item_id == 6))).scalar_one()
    assert row2.job_id == row.job_id


async def test_bazarr_unavailable_needs_review(db_session, library):
    root, movies = library
    fake = FakeArr(movies)

    def broken(req):
        if req.url.host == "bazarr.local":
            return httpx.Response(500)
        return fake(req)

    svc, radarr, _ = await _setup(db_session, root, fake, http=httpx.AsyncClient(transport=httpx.MockTransport(broken)))
    run = await svc.sync_instance(radarr.id, dry_run=True)
    reasons = json.loads(run.summary_json)["reasons"]
    assert reasons.get("BAZARR_UNAVAILABLE", 0) >= 1
    assert reasons["ALREADY_EXISTS_HE_SRT"] == 1  # earlier rules still decided normally


async def test_radarr_unreachable_records_error(db_session, library):
    root, movies = library
    svc, radarr, _ = await _setup(db_session, root, FakeArr(movies),
                                  http=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(401))))
    run = await svc.sync_instance(radarr.id, dry_run=True)
    assert run.error_count == 1
    from app.models import ArrInstance

    await db_session.refresh(radarr)
    assert "unauthorized" in (await db_session.get(ArrInstance, radarr.id)).last_error


async def test_sonarr_episodes_and_bazarr_iw_code(db_session, tmp_path, fixtures_dir, monkeypatch):
    from app import db as dbmod
    from app.config import encrypt_secret, get_settings
    from app.models import ArrInstance
    from app.services.eligibility import EligibilityService

    monkeypatch.setattr(get_settings(), "media_dir", tmp_path)
    show = tmp_path / "tv" / "Show" / "Season 01"
    show.mkdir(parents=True)
    for e in (1, 2):
        (show / f"Show.S01E0{e}.mkv").write_bytes(b"\0")
        shutil.copy(fixtures_dir / "mixed.en.srt", show / f"Show.S01E0{e}.en.srt")

    async def fake_probe(path, cache=None):
        return ProbeResult(audio_langs=["en"])

    monkeypatch.setattr(probe_mod, "probe", fake_probe)
    sonarr_data = {
        "series": {"id": 10, "title": "Show", "tvdbId": 555, "monitored": True},
        "episodes": [{"id": 101, "seasonNumber": 1, "episodeNumber": 1, "title": "Pilot", "monitored": True, "hasFile": True, "episodeFileId": 1, "seriesId": 10},
                     {"id": 102, "seasonNumber": 1, "episodeNumber": 2, "title": "Two", "monitored": True, "hasFile": True, "episodeFileId": 2, "seriesId": 10}],
        "files": [{"id": 1, "path": "/tv/Show/Season 01/Show.S01E01.mkv"}, {"id": 2, "path": "/tv/Show/Season 01/Show.S01E02.mkv"}],
    }
    fake = FakeArr([], wanted_eps=[101], sonarr=sonarr_data)
    s = ArrInstance(name="Sonarr", kind="sonarr", base_url="http://sonarr.local", api_key_enc=encrypt_secret("k"),
                    path_from="/tv", path_to=str(tmp_path / "tv"), require_bazarr_wanted=True)
    b = ArrInstance(name="Bazarr", kind="bazarr", base_url="http://bazarr.local", api_key_enc=encrypt_secret("bazarr-key-123456"))
    db_session.add_all([s, b])
    await db_session.commit()
    svc = EligibilityService(dbmod.session_factory(), None, http=httpx.AsyncClient(transport=httpx.MockTransport(fake)))
    run = await svc.sync_instance(s.id, dry_run=True)
    items = {i["title"]: i["reason"] for i in json.loads(run.summary_json)["items"]}
    assert items == {"Show S01E01 Pilot": "ELIGIBLE", "Show S01E02 Two": "NOT_WANTED_IN_BAZARR"}

    # targeted re-evaluation (webhook path) only touches the requested episode
    fake.calls.clear()
    run2 = await svc.sync_instance(s.id, dry_run=True, only_item_ids={102})
    assert run2.items_checked == 1


async def test_post_write_triggers_bazarr_scan(db_session, library):
    from app.models import Job, MediaEligibility

    root, movies = library
    fake = FakeArr(movies)
    svc, radarr, _ = await _setup(db_session, root, fake)
    job = Job(file_path="/x.srt", output_path="/x.he.srt", status="completed")
    db_session.add(job)
    await db_session.commit()
    db_session.add(MediaEligibility(arr_instance_id=radarr.id, media_type="movie", arr_item_id=6, title="E",
                                    decision="translate", reason_code="ELIGIBLE", job_id=job.id))
    await db_session.commit()
    await svc.post_write_scan(job)
    assert ("PATCH", "bazarr.local/api/movies", {"radarrid": "6", "action": "scan-disk"}) in fake.calls


# ============================================================================ REST API + webhooks
@pytest.fixture
async def api(db_session, library):
    from app.main import app, build_services

    root, movies = library
    fake = FakeArr(movies, wanted_movies=[6])
    svc = build_services()
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    svc.eligibility.http = http
    svc.http = http
    app.state.services = svc
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield client, root, fake


async def test_api_crud_redacts_secrets_and_dry_run_sync(api):
    client, root, fake = api
    r = await client.get("/api/health")
    assert r.status_code == 200 and r.json()["journal_mode"] == "wal"

    r = await client.post("/api/providers", json={"name": "OpenAI", "vendor": "openai", "model_name": "gpt-x", "api_key": "sk-supersecretvalue999"})
    assert r.status_code == 201
    body = r.json()
    assert "sk-supersecretvalue999" not in r.text and body["has_api_key"] and body["api_key_masked"] == "••••e999"
    assert (await client.post("/api/providers", json={"name": "x", "vendor": "openai_compat", "model_name": "m"})).status_code == 422

    r = await client.post("/api/arr", json={"name": "R", "kind": "radarr", "base_url": "http://radarr.local",
                                            "api_key": "radarr-key-123456", "path_from": "/movies", "path_to": str(root)})
    rid = r.json()["id"]
    assert "radarr-key-123456" not in r.text
    await client.post("/api/arr", json={"name": "B", "kind": "bazarr", "base_url": "http://bazarr.local", "api_key": "bazarr-key-123456"})
    t = await client.post(f"/api/arr/{rid}/test")
    assert t.json() == {"ok": True, "message": "radarr 5.0", "latency_ms": t.json()["latency_ms"], "sample": None}

    r = await client.post(f"/api/arr/{rid}/sync?dry_run=true")
    assert r.status_code == 200
    run = r.json()
    # require_bazarr_wanted defaults to False here, so NotWanted is eligible too
    assert run["dry_run"] and run["items_checked"] == 7 and run["queued_count"] == 2
    assert (await client.get("/api/eligibility")).json()["total"] == 0  # dry run persisted nothing

    r = await client.post(f"/api/arr/{rid}/sync?dry_run=false")
    assert r.json()["queued_count"] == 2
    elig = (await client.get("/api/eligibility?decision=translate")).json()
    assert elig["total"] == 2 and {i["reason_code"] for i in elig["items"]} == {"ELIGIBLE"}
    jobs = (await client.get("/api/jobs")).json()
    assert jobs["total"] == 2 and {j["status"] for j in jobs["items"]} == {"queued"}

    # force-override an already-Hebrew title
    he_row = (await client.get("/api/eligibility?reason=ALREADY_EXISTS_HE_SRT")).json()["items"][0]
    r = await client.patch(f"/api/eligibility/{he_row['id']}", json={"force_override": True})
    assert r.json()["decision"] == "translate" and r.json()["reason_code"] == "FORCED_OVERRIDE"


async def test_api_glossary_roundtrip(api):
    client, *_ = api
    r = await client.post("/api/glossaries", json={"external_id": "TMDB:1006", "title": "Eligible", "media_type": "movie",
                                                   "terms": [{"source_term": "Springfield", "hebrew_term": "ספרינגפילד", "gender": "f"}]})
    assert r.status_code == 201 and r.json()["external_id"] == "tmdb:1006"
    gid = r.json()["id"]
    assert (await client.post("/api/glossaries", json={"external_id": "tmdb:1006", "title": "dup"})).status_code == 409
    r = await client.post(f"/api/glossaries/{gid}/terms", json={"source_term": "Bart", "hebrew_term": "בארט", "gender": "m"})
    assert r.status_code == 201
    g = (await client.get(f"/api/glossaries/{gid}")).json()
    assert {t["source_term"] for t in g["terms"]} == {"Springfield", "Bart"}
    assert (await client.delete(f"/api/glossaries/{gid}")).status_code == 204


async def test_api_translate_rejects_paths_outside_roots(api, tmp_path):
    client, root, _ = api
    r = await client.post("/api/jobs/translate", json={"file_path": "/etc/passwd"})
    assert r.status_code == 403
    r = await client.post("/api/jobs/translate", json={"file_path": str(root / "Eligible" / "Eligible.en.srt")})
    assert r.status_code == 202 and r.json()["output_path"].endswith("Eligible.he.srt")


async def test_webhooks_test_event_and_targeted_reevaluation(api):
    client, root, fake = api
    r = await client.post("/api/arr", json={"name": "R", "kind": "radarr", "base_url": "http://radarr.local",
                                            "api_key": "radarr-key-123456", "path_from": "/movies", "path_to": str(root)})
    rid = r.json()["id"]
    for kind in ("radarr", "sonarr", "bazarr"):
        r = await client.post(f"/api/webhooks/{kind}", json={"eventType": "Test"})
        assert r.status_code == 202 and r.json()["event"] == "Test"

    r = await client.post(f"/api/webhooks/radarr?instance_id={rid}", json={"eventType": "Download", "movie": {"id": 6}})
    assert r.status_code == 202 and r.json()["queued_reevaluation"]["movie_id"] == 6
    elig = (await client.get("/api/eligibility")).json()  # background task ran after the response
    assert elig["total"] == 1 and elig["items"][0]["arr_item_id"] == 6
    assert ("GET", "radarr.local/api/v3/movie/6", {}) in fake.calls
    assert ("GET", "radarr.local/api/v3/movie", {}) not in fake.calls  # no full-library walk

    r = await client.post("/api/webhooks/radarr", json={"eventType": "Grab", "movie": {"id": 6}})
    assert r.json()["ignored"] == "grab"


async def test_webhook_token_enforced(api, monkeypatch):
    from app.config import get_settings

    client, *_ = api
    monkeypatch.setattr(get_settings(), "webhook_token", "s3cret")
    assert (await client.post("/api/webhooks/radarr", json={"eventType": "Test"})).status_code == 401
    assert (await client.post("/api/webhooks/radarr?token=s3cret", json={"eventType": "Test"})).status_code == 202
