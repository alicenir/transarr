"""Runtime settings, Fernet secret handling and log redaction."""
from __future__ import annotations

import logging
import os
import re
import threading
from functools import lru_cache
from pathlib import Path
from typing import Literal

from cryptography.fernet import Fernet, InvalidToken
from pydantic_settings import BaseSettings, SettingsConfigDict

SdhMode = Literal["translate", "strip_tags", "skip"]
OutputProfile = Literal["clean_utf8", "rtl_marks", "ass_rtl"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="IVRISUB_", env_file=".env", extra="ignore")

    config_dir: Path = Path("/config")
    media_dir: Path = Path("/media")
    database_url: str | None = None  # default: sqlite+aiosqlite:///{config_dir}/ivritsub.db
    secret_key: str | None = None
    static_dir: Path = Path(__file__).parent / "static"
    port: int = 8787
    log_level: str = "INFO"

    # pipeline
    batch_size: int = 25
    context_before: int = 3
    context_after: int = 2
    prompt_version: str = "v1"
    sdh_mode: SdhMode = "translate"
    default_profile: OutputProfile = "rtl_marks"
    write_bom: bool = False
    max_line_chars: int = 42
    max_lines: int = 2
    leak_threshold: float = 0.45
    secondary_min_alpha: int = 12
    primary_retries: int = 2
    fallback_retries: int = 1
    enable_polish: bool = False
    worker_concurrency: int = 2
    detect_langs: str = (
        "en,he,es,fr,de,it,pt,ru,uk,ar,tr,ja,ko,zh,hi,nl,pl,sv,da,no,fi,el,cs,ro,hu,th,vi,id,fa"
    )

    # probe cache
    probe_ttl_seconds: int = 6 * 3600

    # watcher
    watch_paths: str = ""
    watch_interval_seconds: int = 300

    # optional shared secret for /api/webhooks/* (?token=...)
    webhook_token: str | None = None

    @property
    def effective_batch_size(self) -> int:
        return max(10, min(50, self.batch_size))

    @property
    def db_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite+aiosqlite:///{(self.config_dir / 'ivritsub.db').as_posix()}"

    @property
    def watch_path_list(self) -> list[Path]:
        return [Path(p.strip()) for p in self.watch_paths.split(",") if p.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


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
    # write with restrictive perms where the OS supports it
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
        logging.getLogger(__name__).error("Unable to decrypt stored secret (wrong IVRISUB_SECRET_KEY?)")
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
    re.compile(r"((?:api[_-]?key|apikey|x-api-key|authorization|key)=)([^&\s\"']+)", re.I),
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
