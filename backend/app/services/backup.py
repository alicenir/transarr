"""Backups of the whole database (settings, services, history, glossary, cache) and restoring one.

A backup is a plain SQLite copy made with VACUUM INTO, kept in /config/backups. Keys inside stay encrypted with
this install's secret key, so a backup restored on another install needs the same key or the keys typed again.
A restore is staged next to the database and swapped in when TransArr starts, so nothing is replaced under a
running app; the database it replaces is kept as a backup of its own.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from cryptography.fernet import InvalidToken
from sqlalchemy.ext.asyncio import AsyncEngine

from ..config import Settings, get_fernet

log = logging.getLogger(__name__)
NAME = re.compile(r"^transarr-[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{6}(-[a-z-]+)?\.db$")
STAGED = "transarr.restore.db"


class BackupError(Exception):
    """Something a person can fix, said plainly."""


@dataclass
class Info:
    name: str
    size: int
    created: str
    kind: str  # scheduled|manual|before-restore|before-update|uploaded

    def view(self) -> dict:
        return {"name": self.name, "size": self.size, "created": self.created, "kind": self.kind}


def folder(settings: Settings) -> Path:
    return settings.config_dir / "backups"


def _db_file(settings: Settings) -> Path | None:
    """The SQLite file, if TransArr uses the default one in /config."""
    url = settings.db_url
    prefix = "sqlite+aiosqlite:///"
    return Path(url[len(prefix):]) if url.startswith(prefix) else None


def _new_name(kind: str) -> str:
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    return f"transarr-{stamp}.db" if kind == "scheduled" else f"transarr-{stamp}-{kind}.db"


def _kind(name: str) -> str:
    m = re.match(r"^transarr-[0-9-]{17}-([a-z-]+)\.db$", name)
    return m.group(1) if m else "scheduled"


def path_of(settings: Settings, name: str) -> Path:
    if not NAME.match(name):
        raise BackupError("That is not a backup TransArr made.")
    p = folder(settings) / name
    if not p.is_file():
        raise BackupError("That backup is gone.")
    return p


def listing(settings: Settings) -> list[Info]:
    d = folder(settings)
    if not d.is_dir():
        return []
    out = []
    for p in d.iterdir():
        if p.is_file() and NAME.match(p.name):
            st = p.stat()
            out.append(Info(p.name, st.st_size, datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(), _kind(p.name)))
    return sorted(out, key=lambda i: i.created, reverse=True)


async def make(engine: AsyncEngine, settings: Settings, kind: str = "manual") -> Info:
    d = folder(settings)
    d.mkdir(parents=True, exist_ok=True)
    target = d / _new_name(kind)
    if target.exists():
        raise BackupError("A backup was made this very second. Try again in a moment.")
    async with engine.connect() as conn:
        conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
        await conn.exec_driver_sql("VACUUM INTO ?", (str(target),))
    st = target.stat()
    return Info(target.name, st.st_size, datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(), kind)


def prune(settings: Settings, keep: int, kind: str = "scheduled") -> int:
    """Keep the newest automatic backups; ones you made yourself or before a restore are never removed here."""
    # by the date in the name: copying the config folder gives every file the same or a new time
    old = sorted((i for i in listing(settings) if i.kind == kind), key=lambda i: i.name, reverse=True)[keep:]
    for i in old:
        (folder(settings) / i.name).unlink(missing_ok=True)
    return len(old)


def check(path: Path) -> dict:
    """Is this a TransArr database, and can this install read the keys inside it?"""
    try:
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    except sqlite3.Error as e:
        raise BackupError("That file can't be opened as a TransArr backup.") from e
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"settings", "services", "translation_requests"} <= tables:
            raise BackupError("That file is a database, but not one from TransArr.")
        token = con.execute("SELECT api_key_enc FROM services WHERE api_key_enc IS NOT NULL LIMIT 1").fetchone()
        titles = con.execute("SELECT count(*) FROM translation_requests").fetchone()[0]
    except sqlite3.DatabaseError as e:
        raise BackupError("That file can't be opened as a TransArr backup.") from e
    finally:
        con.close()
    keys_ok = True
    if token:
        try:
            get_fernet().decrypt(token[0].encode())
        except (InvalidToken, ValueError):
            keys_ok = False
    return {"keys_ok": keys_ok, "translations": titles}


def stage(settings: Settings, source: Path) -> dict:
    """Put a backup in place to be swapped in at the next start."""
    if _db_file(settings) is None:
        raise BackupError("Restoring works only with the built-in database.")
    facts = check(source)
    shutil.copyfile(source, settings.config_dir / STAGED)
    return facts


def apply_staged(settings: Settings) -> str | None:
    """At start, before the database opens: swap a staged backup in, keeping the current database as a backup."""
    staged = settings.config_dir / STAGED
    db = _db_file(settings)
    if not staged.exists() or db is None:
        return None
    try:
        check(staged)
    except BackupError as e:
        staged.unlink(missing_ok=True)
        log.error("The backup waiting to be restored was not usable: %s", e)
        return None
    d = folder(settings)
    d.mkdir(parents=True, exist_ok=True)
    if db.exists():
        con = sqlite3.connect(db)
        try:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            con.close()
        shutil.move(db, d / _new_name("before-restore"))
    for extra in ("-wal", "-shm"):
        Path(f"{db}{extra}").unlink(missing_ok=True)
    os.replace(staged, db)
    log.info("Restored a backup; the database it replaced is in %s", d)
    return "restored"
