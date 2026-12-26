"""HTTP API: auth, settings auto-save, services, library views, requests, webhooks."""
import httpx
import pytest

from app.main import create_app

from .conftest import SRT_EN, make_video


@pytest.fixture
async def client(services):
    app = create_app()
    app.state.services = services
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


async def test_health_and_status(client):
    assert (await client.get("/api/health")).json()["status"] == "ok"
    st = (await client.get("/api/status")).json()
    assert st["radarr"] and st["sonarr"] and st["services"] == 1


async def test_settings_mask_secrets_and_validate(client):
    s = (await client.get("/api/settings")).json()
    assert s["radarr_api_key"] == {"set": True, "masked": s["radarr_api_key"]["masked"]}
    assert "rk-123456789" not in str(s)
    r = await client.patch("/api/settings", json={"max_line_chars": 5})
    assert r.status_code == 422
    r = await client.patch("/api/settings", json={"automation_schedule": "not cron"})
    assert r.status_code == 422
    r = await client.patch("/api/settings", json={"target_languages": ["Hebrew", "ar"], "radarr_api_key": s["radarr_api_key"]})
    assert r.status_code == 200 and r.json()["changed"] == ["target_languages"]
    assert r.json()["settings"]["target_languages"] == ["he", "ar"]


async def test_auth_flow(client):
    r = await client.patch("/api/settings", json={"auth_enabled": True})
    assert r.status_code == 422  # need a user first
    assert (await client.post("/api/auth/users", json={"username": "admin", "password": "correct horse"})).status_code == 200
    assert (await client.patch("/api/settings", json={"auth_enabled": True})).status_code == 200
    assert (await client.get("/api/movies")).status_code == 401
    assert (await client.post("/api/auth/users", json={"username": "x", "password": "12345678"})).status_code == 401
    assert (await client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})).status_code == 401
    assert (await client.post("/api/auth/login", json={"username": "admin", "password": "correct horse"})).status_code == 200
    assert (await client.get("/api/movies")).status_code == 200  # cookie session
    await client.post("/api/auth/logout")
    assert (await client.get("/api/movies")).status_code == 401
    key = client._transport.app.state.services.store["api_key"]  # type: ignore[attr-defined]
    assert (await client.get("/api/movies", headers={"X-Api-Key": key})).status_code == 200
    assert (await client.get(f"/api/movies?apikey={key}")).status_code == 200
    assert (await client.get("/api/health")).status_code == 200  # always public
    assert (await client.get("/api/auth/state")).json()["auth_enabled"] is True


async def test_sign_in_picture(client, world, services):
    def pictures(n):
        return [{"coverType": k, "remoteUrl": f"https://img.test/{k}-{n}.jpg", "url": f"/MediaCover/{n}/{k}.jpg"} for k in ("poster", "fanart", "clearlogo")]

    world.add_movie(1, "Heat", "/movies/Heat (1995)/Heat.mkv", 1995)
    world.add_movie(2, "Plain", "/movies/Plain (2001)/Plain.mkv", 2001)  # only a poster: never used
    world.add_series(7, "Dark", "/tv/Dark", [(1, 1, "/tv/Dark/Season 01/Dark - S01E01.mkv")])
    world.movies[0]["images"], world.series[0]["images"] = pictures(1), pictures(7)
    await services.library.sync_movies()
    await services.library.sync_shows()
    assert (await client.get("/api/auth/picture")).json() is None  # no login, so no such page
    await client.post("/api/auth/users", json={"username": "admin", "password": "correct horse"})
    await client.patch("/api/settings", json={"auth_enabled": True})
    client.cookies.clear()
    first = (await client.get("/api/auth/picture")).json()  # before signing in
    for _ in range(6):
        p = (await client.get(f"/api/auth/picture?last={first['key']}")).json()
        assert p["key"] != first["key"] and p["title"] in ("Heat", "Dark")  # another one each time
        first = p
    n = {"Heat": 1, "Dark": 7}[p["title"]]
    assert (p["wide"], p["tall"], p["logo"]) == tuple(f"https://img.test/{k}-{n}.jpg" for k in ("fanart", "poster", "clearlogo"))
    assert set(p) == {"key", "title", "year", "wide", "tall", "logo"}
    await services.store.update({"login_pictures": False})
    assert (await client.get("/api/auth/picture")).json() is None


async def test_services_crud_and_test(client):
    lst = (await client.get("/api/services")).json()
    assert lst[0]["has_api_key"] and "llm-key" not in str(lst)
    r = await client.post("/api/services", json={"provider": "anthropic", "name": "Claude", "model": "claude-haiku-5-5",
                                                 "api_key": "sk-ant-secret-abcdef"})
    sid = r.json()["id"]
    assert r.json()["api_key_masked"].endswith("cdef") and "secret" not in r.json()["api_key_masked"]
    await client.post("/api/services/reorder", json={"ids": [sid, lst[0]["id"]]})
    assert [s["id"] for s in (await client.get("/api/services")).json()] == [sid, lst[0]["id"]]
    t = (await client.post(f"/api/services/{lst[0]['id']}/test")).json()
    assert t["ok"] and t["lines"][0]["target"]
    assert (await client.post("/api/services", json={"provider": "nope", "name": "x", "model": "m"})).status_code == 422


async def test_connection_test_reports_version(client):
    r = (await client.post("/api/connections/test", json={"kind": "radarr"})).json()
    assert r["ok"] and r["version"] == "5.0" and r["root_folders"] == ["/movies"]


async def test_movies_listing_filters_and_translate(client, services, world):
    md = services.media / "movies"
    make_video(md / "A", "A", {"en": SRT_EN})
    make_video(md / "B", "B", {"en": SRT_EN, "he": "1\n00:00:01,000 --> 00:00:02,000\nשלום\n"})
    make_video(md / "C", "C")
    world.add_movie(1, "A", "/movies/A/A.mkv")
    world.add_movie(2, "B", "/movies/B/B.mkv")
    world.add_movie(3, "C", "/movies/C/C.mkv")
    await services.library.sync_movies()
    all_ = (await client.get("/api/movies")).json()
    assert all_["total"] == 3
    missing = (await client.get("/api/movies?filter=missing")).json()
    assert [m["title"] for m in missing["items"]] == ["A", "C"]
    no_subs = (await client.get("/api/movies?filter=no_subtitles")).json()
    assert [m["title"] for m in no_subs["items"]] == ["C"]
    a = missing["items"][0]
    assert a["targets"]["he"]["state"] == "missing" and a["source"]["lang"] == "en"
    r = (await client.post(f"/api/movies/{a['id']}/translate", json={})).json()
    assert r["queued"] == 1
    a2 = (await client.get(f"/api/movies/{a['id']}")).json()
    assert a2["targets"]["he"]["request"]["status"] == "pending"
    assert (await client.get("/api/movies?filter=translating")).json()["total"] == 1
    c = missing["items"][1]
    r = (await client.post(f"/api/movies/{c['id']}/translate", json={})).json()
    assert r == {"queued": 0, "reason": "no source subtitle"}
    r = await client.patch(f"/api/movies/{c['id']}", json={"include": False, "delay_hours": 12})
    assert r.json() == {"ok": True, "include": False, "delay_hours": 12}


async def test_request_detail_edit_and_download(client, services, world):
    make_video(services.media / "movies" / "A", "A", {"en": SRT_EN})
    world.add_movie(1, "A", "/movies/A/A.mkv")
    await services.library.sync_movies()
    movie = (await client.get("/api/movies")).json()["items"][0]
    await client.post(f"/api/movies/{movie['id']}/translate", json={})
    req = (await client.get("/api/requests")).json()["items"][0]
    await services.translator.run(req["id"])
    detail = (await client.get(f"/api/requests/{req['id']}")).json()
    assert detail["status"] == "completed" and detail["rtl"] and len(detail["lines"]) == 7
    line = detail["lines"][0]
    r = await client.patch(f"/api/requests/{req['id']}/lines/{line['id']}", json={"target": "שורה ערוכה ידנית"})
    assert r.json()["line"]["status"] == "edited"
    dl = await client.get(f"/api/requests/{req['id']}/download")
    assert "שורה ערוכה ידנית" in dl.content.decode("utf-8")
    assert (await client.post(f"/api/requests/{req['id']}/cancel")).status_code == 409


async def test_file_request_outside_media_forbidden(client):
    r = await client.post("/api/requests", json={"source_path": "/etc/passwd.srt", "target_lang": "he"})
    assert r.status_code == 403


async def test_shows_listing_rollup(client, services, world):
    tv = services.media / "tv" / "S"
    make_video(tv, "S.S01E01", {"en": SRT_EN})
    make_video(tv, "S.S01E02", {"en": SRT_EN, "he": "1\n00:00:01,000 --> 00:00:02,000\nשלום\n"})
    world.add_series(9, "S", "/tv/S", [(1, 1, "/tv/S/S.S01E01.mkv"), (1, 2, "/tv/S/S.S01E02.mkv")])
    await services.library.sync_shows()
    shows = (await client.get("/api/shows")).json()
    assert shows["items"][0]["episodes"] == 2 and shows["items"][0]["missing"] == 1
    detail = (await client.get(f"/api/shows/{shows['items'][0]['id']}")).json()
    assert detail["seasons"][0]["missing"] == 1 and len(detail["seasons"][0]["episodes"]) == 2
    r = (await client.post(f"/api/shows/{detail['id']}/translate", json={})).json()
    assert r["queued"] == 1 and r["skipped"] == 1


async def test_a_webhook_starts_nothing_while_automatic_translation_is_off(client, services, world):
    make_video(services.media / "movies" / "W", "W", {"en": SRT_EN})
    world.add_movie(11, "W", "/movies/W/W.mkv")
    r = (await client.post("/api/webhooks/radarr", json={"eventType": "Download", "movie": {"id": 11}})).json()
    assert r["ok"] and r["queued"] == 0 and "off" in r["reason"]
    assert [m["title"] for m in (await client.get("/api/movies")).json()["items"]] == ["W"]  # but the library knows it at once
    make_video(services.media / "tv" / "S", "S.S01E01", {"en": SRT_EN})
    world.add_series(9, "S", "/tv/S", [(1, 1, "/tv/S/S.S01E01.mkv")])
    r = (await client.post("/api/webhooks/sonarr", json={"eventType": "Download", "series": {"id": 9}, "episodes": [{"id": 9001}]})).json()
    assert r["ok"] and r["queued"] == 0 and "off" in r["reasons"][0]
    assert not world.llm_calls


async def test_a_webhook_address_goes_on_working_when_a_login_is_added_later(client):
    before = (await client.get("/api/connections/webhooks")).json()
    await client.post("/api/auth/users", json={"username": "tester", "password": "long-enough-1"})
    await client.patch("/api/settings", json={"auth_enabled": True})
    client.cookies.clear()
    for app in ("radarr", "sonarr"):
        path = before[app].split("/api/", 1)[1]
        assert (await client.post(f"/api/{path}", json={"eventType": "Test"})).json()["ok"]
        assert (await client.post(f"/api/{path.split('?')[0]}", json={"eventType": "Test"})).status_code == 401


async def test_webhooks(client, services, world):
    await services.store.update({"automation_enabled": True})
    assert (await client.post("/api/webhooks/radarr", json={"eventType": "Test"})).json()["ok"]
    make_video(services.media / "movies" / "W", "W", {"en": SRT_EN})
    world.add_movie(11, "W", "/movies/W/W.mkv")
    r = (await client.post("/api/webhooks/radarr", json={"eventType": "Download", "movie": {"id": 11}})).json()
    assert r["ok"] and r["queued"] == 1
    tv = services.media / "tv" / "S"
    make_video(tv, "S.S01E01", {"en": SRT_EN})
    world.add_series(9, "S", "/tv/S", [(1, 1, "/tv/S/S.S01E01.mkv")])
    r = (await client.post("/api/webhooks/sonarr", json={"eventType": "Download", "series": {"id": 9},
                                                         "episodes": [{"id": 9001}]})).json()
    assert r["ok"] and r["queued"] == 1


async def test_glossary_crud(client):
    r = await client.post("/api/glossary", json={"source_term": "Walter", "target_term": "וולטר", "target_lang": "heb"})
    assert r.json()["target_lang"] == "he" and r.json()["scope"] == "global"
    assert len((await client.get("/api/glossary")).json()) == 1
    assert (await client.post("/api/glossary", json={"source_term": "x", "target_term": "y", "show_id": 999})).status_code == 404


async def test_tasks_and_languages(client):
    tasks = {t["name"]: t for t in (await client.get("/api/tasks")).json()}
    assert set(tasks) == {"movies_sync", "rewrite", "shows_sync", "folders_sync", "automation", "checkup", "cleanup", "backup", "checkup", "updates"}
    assert tasks["backup"]["enabled"] is True
    assert tasks["automation"]["enabled"] is False
    langs = (await client.get("/api/languages")).json()
    he = next(x for x in langs if x["code"] == "he")
    assert he["rtl"] is True


async def test_stats_counts_missing(client, services, world):
    md = services.media / "movies"
    make_video(md / "A", "A", {"en": SRT_EN})
    make_video(md / "B", "B", {"he": "1\n00:00:01,000 --> 00:00:02,000\nשלום\n"})
    for i, n in enumerate("AB", start=1):
        world.add_movie(i, n, f"/movies/{n}/{n}.mkv")
    world.add_movie(3, "Lost", "/movies/Lost/Lost.mkv")
    await services.library.sync_movies()
    lib = (await client.get("/api/stats")).json()["library"]
    assert (lib["movies"], lib["movies_missing"], lib["episodes_missing"], lib["files_not_found"]) == (3, 1, 0, 1)


async def test_ui_logs_are_redacted(client, services):
    import logging

    from app.services.events import log_buffer

    logger = logging.getLogger("transarr.test")
    logger.addHandler(log_buffer)
    try:
        try:
            raise RuntimeError("call to http://x/api?apikey=rk-123456789 failed")
        except RuntimeError:
            logger.exception("sync failed with rk-123456789")
    finally:
        logger.removeHandler(log_buffer)
    body = (await client.get("/api/log/export")).text
    assert "sync failed" in body and "RuntimeError" in body
    assert "rk-123456789" not in body


async def test_a_refused_key_is_said_in_plain_words(client, world):
    from app.api.routes_services import in_plain_words
    from app.services.router import ProviderError
    for status, text, word in ((401, "HTTP 401: Unauthorized", "didn't accept this API key"), (400, "HTTP 400: API key not valid", "didn't accept this API key"),
                               (400, "HTTP 400: Your credit balance is too low", "no credit"), (429, "HTTP 429: insufficient_quota", "no credit"),
                               (429, "HTTP 429", "too many requests"), (404, "HTTP 404", "model or address"), (None, "transport error ConnectError", "no answer")):
        assert word in in_plain_words(ProviderError(text, status))
    sid = (await client.get("/api/services")).json()[0]["id"]
    world.llm_mode = "refused"
    r = (await client.post(f"/api/services/{sid}/test")).json()
    assert r["ok"] is False and "didn't accept this API key" in r["error"] and not r.get("lines")


async def test_every_link_to_a_key_is_a_full_address(client):
    links = [p["key_url"] for p in (await client.get("/api/services/providers")).json() if p["needs_key"]]
    assert links and all(x.startswith("https://") for x in links)


async def test_the_first_visit_can_be_skipped_and_stays_skipped(client):
    assert (await client.get("/api/auth/state")).json()["onboarding_done"] is False
    assert (await client.patch("/api/settings", json={"onboarding_done": True})).status_code == 200
    assert (await client.get("/api/auth/state")).json()["onboarding_done"] is True
