"""Email: what goes out, and what people read when it doesn't."""
import datetime
import json
import socket
import ssl

import pytest

from .fake_smtp import PASSWORD, USER, FakeSmtp

TYPED = {"host": "127.0.0.1", "security": "none", "username": USER, "password": PASSWORD, "to": "dana@home.test"}


@pytest.fixture
def post_office():
    with FakeSmtp() as server:
        yield server
        server.shutdown()


async def test_a_test_message(client, services, post_office):
    async def test(**typed):
        r = await client.post("/api/auth/mail/test", json={**TYPED, "port": post_office.port, **typed})
        return r.status_code, r.json().get("detail", "")

    assert await test() == (200, "")
    [m] = post_office.got
    assert m["To"] == "dana@home.test" and m["From"] == f"TransArr <{USER}>" and m["Message-ID"].endswith("@home.test>")
    assert services.store["mail_host"] == ""  # testing saves nothing
    assert (await test(sender="tv@home.test"))[0] == 200 and "tv@home.test" in post_office.got[1]["From"]

    assert "app password" in (await test(password="wrong"))[1]
    assert "doesn't accept" in (await test(to="nobody@home.test"))[1]
    assert (await test(to="dana"))[0] == 422
    assert (await test(to="dana@home.test\r\nBcc: all@home.test"))[0] == 422
    assert (await test(host="http://x"))[0] == 422 and (await test(port=0))[0] == 422
    assert "address TransArr sends from" in (await test(username="me", password=""))[1]
    assert "STARTTLS" not in (await test(security="starttls"))[1] and "Security" in (await test(security="starttls"))[1]
    assert "No secure connection" in (await test(security="tls"))[1]
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        closed = free.getsockname()[1]
    assert "no answer" in (await test(port=closed))[1]
    assert len(post_office.got) == 2

    await services.store.update(post_office.settings())
    assert await test(password=None) == (200, "")  # the saved one
    shown = (await client.get("/api/settings")).json()
    assert shown["mail_password"]["set"] and PASSWORD not in json.dumps(shown)


async def test_a_certificate_nobody_vouches_for(client, tmp_path):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key, name, now = ec.generate_private_key(ec.SECP256R1()), x509.Name([]), datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=1)).sign(key, hashes.SHA256()))
    pem = tmp_path / "x.pem"
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    with FakeSmtp(tls=context) as server:
        r = await client.post("/api/auth/mail/test", json={**TYPED, "port": server.port, "security": "tls"})
        assert r.status_code == 409 and "can't be trusted" in r.json()["detail"] and not server.got
        server.shutdown()
