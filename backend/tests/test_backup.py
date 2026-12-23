"""Backups: made from the live database, listed, pruned, downloaded, and restored at the next start."""
import os
import shutil
import sqlite3

import pytest

from app.api import routes_backup
from app.config import get_settings
from app.db import get_engine
from app.services import backup
from app.services.backup import BackupError


def _sql(path, statement: str) -> list:
    con = sqlite3.connect(path)
    try:
        rows = con.execute(statement).fetchall()
        con.commit()
        return rows
    finally:
        con.close()


@pytest.fixture
def here(tmp_path, monkeypatch):
    s = get_settings().model_copy(update={"config_dir": tmp_path / "config", "database_url": None})
    s.config_dir.mkdir()
    monkeypatch.setattr(routes_backup, "get_settings", lambda: s)
    monkeypatch.setattr(routes_backup, "in_container", lambda: False)
    return s


async def test_make_list_download_delete(services, client, here):
    await services.store.update({"custom_instructions": "Keep it short."})
    made = (await client.post("/api/backups")).json()
    assert made["kind"] == "manual" and made["size"] > 0
    listed = (await client.get("/api/backups")).json()
    assert [b["name"] for b in listed["backups"]] == [made["name"]] and listed["can_restart"] is False

    got = await client.get(f"/api/backups/{made['name']}")
    assert got.status_code == 200 and got.content[:16] == b"SQLite format 3\x00"
    assert _sql(backup.folder(here) / made["name"], "SELECT value FROM settings WHERE key='custom_instructions'")[0][0] == '"Keep it short."'

    assert (await client.get("/api/backups/..%2F.secret_key")).status_code == 404
    assert (await client.get("/api/backups/transarr.db")).status_code == 404
    assert (await client.delete(f"/api/backups/{made['name']}")).json() == {"ok": True}
    assert (await client.get("/api/backups")).json()["backups"] == []


async def test_scheduled_ones_are_pruned_but_yours_are_kept(services, here):
    folder = backup.folder(here)
    folder.mkdir()
    for day in range(1, 7):
        (folder / f"transarr-2026-01-0{day}-040000.db").write_bytes(b"x")
    (folder / "transarr-2026-01-01-120000-manual.db").write_bytes(b"x")
    (folder / "transarr-2026-01-01-130000-before-restore.db").write_bytes(b"x")
    os.utime(folder / "transarr-2026-01-01-040000.db")  # the oldest was copied last
    assert backup.prune(here, 4) == 2
    names = {i.name for i in backup.listing(here)}
    assert "transarr-2026-01-01-040000.db" not in names and "transarr-2026-01-06-040000.db" in names
    assert {"transarr-2026-01-01-120000-manual.db", "transarr-2026-01-01-130000-before-restore.db"} <= names
    kinds = {i.kind for i in backup.listing(here)}
    assert kinds == {"scheduled", "manual", "before-restore"}


async def test_scheduled_task_backs_up(services, monkeypatch, here):
    import app.main as main_mod

    monkeypatch.setattr(main_mod, "get_settings", lambda: here)
    msg = await services.tasks.tasks["backup"].func()
    assert msg.startswith("saved transarr-") and [i.kind for i in backup.listing(here)] == ["scheduled"]


async def test_restore_is_staged_then_swapped_in_at_start(services, client, here):
    made = (await client.post("/api/backups")).json()
    r = (await client.post("/api/backups/restore", json={"name": made["name"]})).json()
    assert r["keys_ok"] is True and r["restarting"] is False
    staged = here.config_dir / backup.STAGED
    assert staged.exists()

    current = here.config_dir / "transarr.db"
    current.write_bytes(b"")  # stands in for the database that is replaced
    _sql(current, "CREATE TABLE old (x)")
    assert backup.apply_staged(here) == "restored"
    assert not staged.exists()
    tables = {r[0] for r in _sql(current, "SELECT name FROM sqlite_master")}
    assert "translation_requests" in tables and "old" not in tables
    assert [i.kind for i in backup.listing(here) if i.kind == "before-restore"] == ["before-restore"]
    assert backup.apply_staged(here) is None  # nothing waiting


async def test_upload_checks_the_file(services, client, here):
    bad = await client.post("/api/backups/upload", content=b"not a database at all, just some text" * 10)
    assert bad.status_code == 400 and "TransArr backup" in bad.json()["detail"]
    other = here.config_dir / "other.db"
    _sql(other, "CREATE TABLE notes (x)")
    resp = await client.post("/api/backups/upload", content=other.read_bytes())
    assert resp.status_code == 400 and "not one from TransArr" in resp.json()["detail"]
    assert not (here.config_dir / backup.STAGED).exists()

    info = await backup.make(get_engine(), here, "manual")
    ok = await client.post("/api/backups/upload", content=(backup.folder(here) / info.name).read_bytes())
    assert ok.status_code == 200 and ok.json()["translations"] == 0
    assert (here.config_dir / backup.STAGED).exists()
    assert [p.name for p in here.config_dir.iterdir() if p.suffix == ".db" and p.name != backup.STAGED] == ["other.db"]


async def test_keys_from_another_install_are_reported(services, here, monkeypatch):
    from cryptography.fernet import Fernet

    info = await backup.make(get_engine(), here, "manual")
    path = backup.folder(here) / info.name
    other = Fernet(Fernet.generate_key())
    monkeypatch.setattr(backup, "get_fernet", lambda: other)
    assert backup.check(path)["keys_ok"] is False
    with pytest.raises(BackupError):
        backup.path_of(here, "nope.db")
    shutil.rmtree(backup.folder(here))
