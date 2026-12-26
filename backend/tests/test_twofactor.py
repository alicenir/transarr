"""The second step of the sign-in: codes, recovery codes, guessing, and the QR code."""
import base64
import sqlite3
import time

import pytest

from app import unlock
from app.models import User
from app.services import auth, qr, twofactor

PW = "correct horse"


def test_codes_match_the_standard():
    secret = base64.b32encode(b"12345678901234567890").decode()  # the examples in RFC 6238, last six digits
    for when, code in ((59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (20000000000, "353130")):
        assert twofactor.code_at(secret, when // 30) == code
        assert twofactor.matching_step(secret, code, when) == when // 30
    assert twofactor.matching_step(secret, "287082", 59 + 30) == 1  # half a minute late is fine
    assert twofactor.matching_step(secret, "287082", 59 + 90) is None
    assert twofactor.matching_step(secret, "287082", 59, last=1) is None  # used before
    assert twofactor.matching_step(secret, "\u0662\u0668\u0667\u0660\u0668\u0662", 59) is None  # digits of another alphabet: wrong, not a crash


def test_qr_code():
    # what ffmpeg's QR reader was given and read back when this was written, for every size
    text = twofactor.app_address("JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP", "demo")
    m = qr.matrix(text)
    assert len(m) == 37 and all(len(r) == 37 for r in m)
    assert [m[0][i] for i in range(8)] == [1, 1, 1, 1, 1, 1, 1, 0] and m[29][8] == 1
    assert qr._correction([32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17], 10) == [196, 35, 39, 119, 235, 215, 231, 226, 93, 23]
    assert qr.drawing(text)["size"] == 45
    assert len(twofactor.app_address(twofactor.new_secret(), "\u05e9" * 100).encode()) <= 213  # a long Hebrew name still fits
    qr.matrix(twofactor.app_address(twofactor.new_secret(), "\u05e9" * 100))
    with pytest.raises(ValueError):
        qr.matrix("x" * 214)


@pytest.fixture
async def signed_in(client, services):
    auth._tries.clear()
    await client.post("/api/auth/users", json={"username": "admin", "password": PW})
    await client.post("/api/auth/login", json={"username": "admin", "password": PW})
    await client.patch("/api/settings", json={"auth_enabled": True})
    return client


async def switch_on(client) -> tuple[str, list[str], int]:
    secret = (await client.post("/api/auth/two-factor/start", json={"password": PW})).json()["secret"]
    step = int(time.time()) // 30
    r = await client.post("/api/auth/two-factor/on", json={"code": twofactor.code_at(secret, step)})
    assert r.status_code == 200, r.text
    return secret, r.json()["recovery"], step


async def sign_in(client, code=None, password=PW):
    client.cookies.clear()
    return await client.post("/api/auth/login", json={"username": "admin", "password": password, "code": code})


async def test_two_step_sign_in(signed_in, services):
    client = signed_in
    other = dict(client.cookies)
    await client.post("/api/auth/login", json={"username": "admin", "password": PW})  # this computer; the first one is another
    assert (await client.post("/api/auth/two-factor/start", json={"password": "wrong"})).status_code == 422
    start = (await client.post("/api/auth/two-factor/start", json={"password": PW})).json()
    assert start["qr"]["size"] > 40 and (await client.get("/api/auth/state")).json()["two_factor"] is False
    assert (await client.post("/api/auth/two-factor/on", json={"code": "12"})).status_code == 422  # nothing is on before a right code
    secret, recovery, step = await switch_on(client)
    assert len(set(recovery)) == 8
    state = (await client.get("/api/auth/state")).json()
    assert state["two_factor"] is True and state["recovery_left"] == 8
    assert secret not in str(state)
    client.cookies.clear()
    client.cookies.update(other)
    assert (await client.get("/api/movies")).status_code == 401  # signed out everywhere else

    r = await sign_in(client)
    assert r.json() == {"ok": False, "two_factor": True} and "set-cookie" not in r.headers
    assert (await client.get("/api/movies")).status_code == 401
    assert (await sign_in(client, "000000", password="wrong")).json()["detail"] == "wrong username or password"
    assert (await sign_in(client, twofactor.code_at(secret, step))).status_code == 401  # the code from switching it on is used up
    assert (await sign_in(client, twofactor.code_at(secret, step + 1))).status_code == 200
    assert (await client.get("/api/movies")).status_code == 200
    assert (await sign_in(client, recovery[0].upper().replace("-", " "))).status_code == 200  # typed the way people type
    assert (await client.get("/api/auth/state")).json()["recovery_left"] == 7
    assert (await sign_in(client, recovery[0])).status_code == 401  # once only
    key = services.store["api_key"]
    client.cookies.clear()
    assert (await client.get("/api/movies", headers={"X-Api-Key": key})).status_code == 200  # other apps keep working
    assert (await client.post("/api/auth/two-factor/off", json={"password": PW}, headers={"X-Api-Key": key})).status_code == 403

    assert (await sign_in(client, recovery[1])).status_code == 200
    assert (await client.post("/api/auth/two-factor/off", json={"password": PW, "code": "nope"})).status_code == 422
    fresh = (await client.post("/api/auth/two-factor/recovery", json={"password": PW, "code": recovery[2]})).json()["recovery"]
    assert not set(fresh) & set(recovery)
    assert (await client.post("/api/auth/two-factor/off", json={"password": PW, "code": recovery[3]})).status_code == 422  # the old ones are gone
    assert (await client.post("/api/auth/two-factor/off", json={"password": PW, "code": fresh[0]})).status_code == 200
    assert (await sign_in(client)).json() == {"ok": True}


async def test_codes_cannot_be_guessed(signed_in, monkeypatch):
    _, recovery, _ = await switch_on(signed_in)
    for _ in range(5):
        assert "isn't right" in (await sign_in(signed_in, "zzzz")).json()["detail"]
    r = await sign_in(signed_in, recovery[0])  # even a right one waits now
    assert r.status_code == 401 and "Wait 15 minutes" in r.json()["detail"]
    later = time.time() + 16 * 60
    monkeypatch.setattr(auth.time, "time", lambda: later)
    assert (await sign_in(signed_in, recovery[0])).status_code == 200


async def test_lost_phone_and_codes(signed_in, sessionmaker_, tmp_path, monkeypatch, capsys):
    await switch_on(signed_in)
    async with sessionmaker_() as s:
        file = (await s.connection()).engine.url.database
    monkeypatch.setattr(unlock, "_db_file", lambda _s: __import__("pathlib").Path(file))
    assert unlock.main("nobody") == 0 and "was not on" in capsys.readouterr().out
    assert unlock.main() == 0 and "is off for admin" in capsys.readouterr().out
    with sqlite3.connect(file) as db:
        assert db.execute("SELECT totp_on, totp_enc, recovery_json FROM users").fetchall() == [(0, None, None)]
    assert (await sign_in(signed_in)).json() == {"ok": True}
    async with sessionmaker_() as s:
        assert (await s.get(User, 1)).totp_on is False
