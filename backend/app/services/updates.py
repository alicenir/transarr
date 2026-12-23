"""Is there a newer TransArr? Reads one public file on GitHub once a day and sends nothing about this install."""
from __future__ import annotations

import re

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .. import __version__
from ..settings_store import SettingsStore
from .journal import Journal

URL = "https://raw.githubusercontent.com/alicenir/transarr/main/backend/app/__init__.py"
_VERSION = re.compile(r'__version__ = "(\d+\.\d+\.\d+)"')


def newer(found: str, than: str = __version__) -> bool:
    def parts(v: str) -> tuple[int, ...]:
        return tuple(int(x) for x in re.findall(r"\d+", v))

    return bool(found) and parts(found) > parts(than)


def available(store: SettingsStore) -> str | None:
    """The newer version to tell people about, if there is one."""
    found = store["latest_version"]
    return found if store["update_check"] and newer(found) else None


async def look(sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore, http: httpx.AsyncClient | None = None) -> str:
    try:
        if http is not None:
            r = await http.get(URL)
        else:
            async with httpx.AsyncClient(timeout=15) as client:
                r = await client.get(URL)
        r.raise_for_status()
    except httpx.HTTPError:
        return "GitHub did not answer, trying again tomorrow"
    m = _VERSION.search(r.text)
    if not m:
        return "The version on GitHub could not be read"
    found = m.group(1)
    if not newer(found):
        return "You have the newest version"
    if found != store["latest_version"]:
        await store.update({"latest_version": found})
        await Journal(sessionmaker).note(f"TransArr {found} is out", "Press Pull and redeploy in Portainer, or run docker compose pull and docker compose up -d.", "tasks")
    return f"Version {found} is out"
