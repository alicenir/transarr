"""Notifications to Telegram and Discord: what they say, when they go, and what happens when a channel refuses."""
import json
from urllib.parse import unquote_plus

from sqlalchemy import select

from app.models import Batch, LogEntry, TranslationRequest

from .test_translator import _movie, _sync_alpha

TOKEN, HOOK = "123456:AAbbCCddEEffGGhh", "https://discord.com/api/webhooks/42/abcDEF-123"


async def _setup(services, **more):
    await services.store.update({"notify_telegram_token": TOKEN, "notify_telegram_chat": "777",
                                 "notify_discord_webhook": HOOK, "public_url": "http://192.168.50.8:8787", **more})


async def _translate(services, world, sessionmaker_, batch_id=None):
    await _sync_alpha(services, world)
    await services.automation.queue_movie((await _movie(sessionmaker_)).id, "manual", respect_rules=False)
    async with sessionmaker_() as s:
        req = (await s.execute(select(TranslationRequest))).scalar_one()
        req.batch_id = batch_id
        await s.commit()
    done = await services.translator.run(req.id)
    await services.notifier.drain()
    return done


def _calls(world, host):
    return [(path, unquote_plus(body) if "Content-Disposition" not in body else body) for h, path, body in world.sent if h == host]


async def test_a_finished_title_reaches_both_with_poster_and_numbers(services, world, sessionmaker_):
    await _setup(services)
    done = await _translate(services, world, sessionmaker_)
    [(path, body)] = _calls(world, "api.telegram.org")
    assert path == f"/bot{TOKEN}/sendPhoto" and "poster" in body  # the poster went along as a photo
    assert "Alpha" in body and "Hebrew subtitle is ready." in body and "Lines: <b>7</b>" in body
    assert "<blockquote>" in body and "This is English sentence" in body  # a sample line, with its original
    assert f"http://192.168.50.8:8787/check/{done.id}" in body and "This month: 1 subtitle" in body
    [(path, body)] = _calls(world, "discord.com")
    payload = json.loads(body.split('name="payload_json"')[1].split("\r\n\r\n", 1)[1].split("\r\n--")[0])
    embed = payload["embeds"][0]
    assert embed["thumbnail"]["url"] == "attachment://poster.jpg" and embed["url"].endswith(f"/check/{done.id}")
    assert {f["name"] for f in embed["fields"]} >= {"Lines", "To check", "Cost", "Model", "From"}


async def test_nothing_is_sent_when_nothing_is_set_up(services, world, sessionmaker_):
    await _translate(services, world, sessionmaker_)
    assert not world.sent


async def test_a_bulk_translation_sends_one_summary(services, world, sessionmaker_):
    await _setup(services, notify_discord_webhook="")
    async with sessionmaker_() as s:
        batch = Batch(title="All of Alpha", total=1)
        s.add(batch)
        await s.commit()
    done = await _translate(services, world, sessionmaker_, batch.id)
    assert not world.sent  # no message per title inside a batch
    await services.translator._after_request(done.id)
    await services.notifier.drain()
    [(_, body)] = _calls(world, "api.telegram.org")
    assert "All of Alpha" in body and "Bulk translation finished." in body and "Ready: <b>1 of 1</b>" in body


async def test_a_service_problem_is_sent_once(services, world, sessionmaker_):
    await _setup(services, notify_discord_webhook="")
    world.llm_mode = "down"
    failed = await _translate(services, world, sessionmaker_)
    assert failed.status == "failed"
    [(_, body)] = _calls(world, "api.telegram.org")
    assert "⚠️" in body and "Mock LLM did not answer" in body and "/log" in body
    await services.translator.run(failed.id)  # the same problem again, still open
    await services.notifier.drain()
    assert len(world.sent) == 1


async def test_a_title_that_fails_says_why_with_its_poster(services, world, sessionmaker_):
    await _setup(services, notify_discord_webhook="")
    video = await _sync_alpha(services, world)
    await services.automation.queue_movie((await _movie(sessionmaker_)).id, "manual", respect_rules=False)
    video.with_name("Alpha.en.srt").unlink()
    async with sessionmaker_() as s:
        rid = (await s.execute(select(TranslationRequest.id))).scalar_one()
    assert (await services.translator.run(rid)).status == "failed"
    await services.notifier.drain()
    [(path, body)] = _calls(world, "api.telegram.org")
    assert path.endswith("/sendPhoto") and "❌ <b>Alpha (2020)</b>" in body and "The subtitle to translate is gone" in body and "Sync the library" in body


async def test_a_refused_link_button_is_sent_as_text(services, world, sessionmaker_):
    await _setup(services, notify_discord_webhook="")
    world.chat_answers = [(400, {"ok": False, "description": "Bad Request: BUTTON_URL_INVALID"})]
    await _translate(services, world, sessionmaker_)
    first, second = _calls(world, "api.telegram.org")
    assert "reply_markup" in first[1] and "reply_markup" not in second[1] and "http://192.168.50.8:8787/check/" in second[1]


async def test_a_channel_that_refuses_is_logged_without_its_token(services, world, sessionmaker_):
    await _setup(services, notify_discord_webhook="")
    world.chat_answers = [(401, {"ok": False, "description": "Unauthorized"})] * 3
    await _translate(services, world, sessionmaker_)
    async with sessionmaker_() as s:
        entries = list((await s.execute(select(LogEntry).where(LogEntry.failure.is_(True)))).scalars())
    [e] = entries
    assert e.title == "Telegram did not take a message" and "BotFather" in e.hint
    assert TOKEN not in json.dumps([e.title, e.hint, e.detail])
    assert len(world.sent) == 1  # and that problem isn't sent to Telegram itself


async def test_settings_are_checked_and_the_token_never_shown(services, client):
    r = await client.patch("/api/settings", json={"notify_discord_webhook": "https://example.com/hook"})
    assert r.status_code == 422 and "Discord webhook" in r.text
    assert (await client.patch("/api/settings", json={"notify_telegram_chat": "my chat"})).status_code == 422
    assert (await client.patch("/api/settings", json={"notify_telegram_token": TOKEN, "notify_telegram_chat": "-100123"})).status_code == 200
    s = (await client.get("/api/settings")).json()
    assert s["notify_telegram_token"]["set"] and TOKEN not in json.dumps(s)


async def test_find_my_chat_and_send_a_test(services, world, client):
    world.updates = [{"message": {"chat": {"id": 555, "type": "private", "first_name": "Dana"}}},
                     {"my_chat_member": {"chat": {"id": -100999, "type": "channel", "title": "Movies"}}}]
    r = await client.post("/api/notifications/telegram/chats", json={"token": TOKEN})
    assert r.json()["chats"] == [{"id": "555", "name": "Dana", "kind": "private"}, {"id": "-100999", "name": "Movies", "kind": "channel"}]
    # a test with what was typed, before anything is saved
    r = await client.post("/api/notifications/test", json={"channel": "telegram", "token": TOKEN, "chat": "555"})
    assert r.status_code == 200
    [(path, body)] = _calls(world, "api.telegram.org")
    assert path.endswith("/sendMessage") and "TransArr is connected" in body
    r = await client.post("/api/notifications/test", json={"channel": "discord", "webhook": "https://example.com/hook"})
    assert r.status_code == 422 and len(world.sent) == 1
    world.chat_answers = [(400, {"ok": False, "description": "Bad Request: chat not found"})]
    r = await client.post("/api/notifications/test", json={"channel": "telegram", "token": TOKEN, "chat": "1"})
    assert r.status_code == 409 and "Find my chat" in r.json()["detail"]
