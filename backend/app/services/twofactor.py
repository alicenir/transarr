"""Two-step sign-in: the six digits from an authenticator app (TOTP, RFC 6238) and recovery codes for a lost phone. Pure."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from urllib.parse import quote

STEP = 30  # seconds a code counts; what every authenticator app assumes
RECOVERY = 8
_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"  # without the ones that look alike


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code_at(secret: str, step: int) -> str:
    mac = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    at = mac[-1] & 15
    return f"{(struct.unpack('>I', mac[at:at + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def matching_step(secret: str, code: str, now: float, last: int = 0) -> int | None:
    """The moment this code belongs to; None when it's wrong or was used before. A clock may be half a minute off."""
    here = int(now) // STEP
    for step in (here, here - 1, here + 1):
        if step > last and hmac.compare_digest(code_at(secret, step).encode(), code.encode()):
            return step
    return None


def app_address(secret: str, username: str) -> str:
    """What the QR code says. The name is only shown in the app, so a long one may be cut."""
    name = username[:40]
    while len(quote(name)) > 80:
        name = name[:-1]
    return f"otpauth://totp/TransArr:{quote(name)}?secret={secret}&issuer=TransArr"


def new_code() -> str:
    """Ten letters and digits: too many to guess."""
    return "-".join("".join(secrets.choice(_LETTERS) for _ in range(5)) for _ in range(2))


def new_recovery_codes() -> list[str]:
    return [new_code() for _ in range(RECOVERY)]


def tidy(code: str) -> str:
    return "".join(ch for ch in code.lower() if ch.isalnum())


def recovery_hash(code: str) -> str:
    return hashlib.sha256(tidy(code).encode()).hexdigest()
