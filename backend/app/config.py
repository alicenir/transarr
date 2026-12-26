"""Infrastructure settings (env), Fernet secret handling and log redaction.

Only things that must be known before the database opens live here. Everything a user would
change at runtime (connections, languages, automation, output options) lives in the settings
table, see ``app.settings_store``.
"""
from __future__ import annotations

import logging
import os
import re
import threading
from functools import lru_cache
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TRANSARR_", env_file=".env", extra="ignore")

    config_dir: Path = Path("/config")
    media_dir: Path = Path("/media")
    database_url: str | None = None  # default: sqlite+aiosqlite:///{config_dir}/transarr.db
    secret_key: str | None = None
    static_dir: Path = Path(__file__).parent / "static"
    port: int = 8787
    log_level: str = "INFO"

    # concurrent translation requests (each request also batches internally)
    worker_concurrency: int = 2
    # batches of one request translated in parallel
    batch_parallelism: int = 3
    # languages the offline detector can tell apart (more = more RAM)
    detect_langs: str = (
        "en,he,es,fr,de,it,pt,ru,uk,ar,tr,ja,ko,zh,hi,nl,pl,sv,da,no,fi,el,cs,ro,hu,th,vi,id,fa"
    )
    probe_ttl_seconds: int = 6 * 3600
    # keep finished translation requests (and their per-line history) this many days
    history_days: int = 60

    @property
    def db_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite+aiosqlite:///{(self.config_dir / 'transarr.db').as_posix()}"


@lru_cache
def get_settings() -> Settings:
    return Settings()


#: folders people added that lie outside the media folder (kept up to date by services/folders.py)
added_folders: set[Path] = set()


# --------------------------------------------------------------------------- secrets

_fernet_lock = threading.Lock()
_fernet: Fernet | None = None
_known_secrets: set[str] = set()


def _load_or_create_key(settings: Settings) -> bytes:
    if settings.secret_key:
        return settings.secret_key.strip().encode()
    key_path = settings.config_dir / ".secret_key"
    if key_path.exists():
        return key_path.read_bytes().strip()
    settings.config_dir.mkdir(parents=True, exist_ok=True)
    key = Fernet.generate_key()
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(key)
    return key


def get_fernet() -> Fernet:
    global _fernet
    with _fernet_lock:
        if _fernet is None:
            _fernet = Fernet(_load_or_create_key(get_settings()))
        return _fernet


def reset_fernet() -> None:
    """Test hook."""
    global _fernet
    with _fernet_lock:
        _fernet = None


def encrypt_secret(plain: str | None) -> str | None:
    if not plain:
        return None
    register_secret(plain)
    return get_fernet().encrypt(plain.encode()).decode()


def decrypt_secret(token: str | None) -> str | None:
    if not token:
        return None
    try:
        plain = get_fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        logging.getLogger(__name__).error("Unable to decrypt stored secret (wrong TRANSARR_SECRET_KEY?)")
        return None
    register_secret(plain)
    return plain


def mask_secret(plain: str | None) -> str | None:
    if not plain:
        return None
    return "••••" + plain[-4:] if len(plain) > 8 else "••••"


# --------------------------------------------------------------------------- redaction

_PATTERNS = [
    re.compile(r"(sk-[A-Za-z0-9_\-]{8,})"),
    re.compile(r"(sk-ant-[A-Za-z0-9_\-]{8,})"),
    re.compile(r"(AIza[0-9A-Za-z_\-]{20,})"),
    re.compile(r"((?:api[_-]?key|apikey|x-api-key|authorization|key|token)=)([^&\s\"']+)", re.I),
    re.compile(r"(Bearer\s+)([A-Za-z0-9\._\-]+)", re.I),
]


def register_secret(value: str | None) -> None:
    if value and len(value) >= 6:
        _known_secrets.add(value)


def redact(text: str | None) -> str:
    if not text:
        return text or ""
    out = str(text)
    for s in sorted(_known_secrets, key=len, reverse=True):
        out = out.replace(s, "***REDACTED***")
    for pat in _PATTERNS:
        if pat.groups == 2:
            out = pat.sub(lambda m: m.group(1) + "***REDACTED***", out)
        else:
            out = pat.sub("***REDACTED***", out)
    return out


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # pragma: no cover
            return True
        red = redact(msg)
        if red != msg:
            record.msg, record.args = red, ()
        return True


def setup_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    root.setLevel(level.upper())
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(handler)
    for h in root.handlers:
        if not any(isinstance(f, RedactingFilter) for f in h.filters):
            h.addFilter(RedactingFilter())
    # httpx logs full URLs (which may carry ?apikey=) at INFO
    logging.getLogger("httpx").setLevel(logging.WARNING)
