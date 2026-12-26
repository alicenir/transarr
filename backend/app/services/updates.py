"""Is there a newer TransArr, and can Portainer install it? Reads public addresses on GitHub and sends nothing about
this install.

Updating means calling the webhook Portainer made for this stack. Portainer answers at once and works on its own, so
it can replace the very container that called it. It also answers "fine" when the update fails later, so what was
asked for is remembered and compared with the version that is running, at the next start and after a while."""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import timedelta
from urllib.parse import urlsplit

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .. import __version__
from ..settings_store import SettingsStore
from .journal import Journal, Problem

log = logging.getLogger(__name__)

URL = "https://raw.githubusercontent.com/alicenir/transarr/main/backend/app/__init__.py"
IMAGE = "alicenir/transarr"  # on ghcr.io
LOOK_EVERY = timedelta(hours=24)  # after the last look
LOOK_AGAIN = timedelta(minutes=5)  # opening TransArr looks too, but GitHub gives the same answer for five minutes
_VERSION = re.compile(r'__version__ = "(\d+\.\d+\.\d+)"')


def newer(found: str, than: str = __version__) -> bool:
    def parts(v: str) -> tuple[int, ...]:
        return tuple(int(x) for x in re.findall(r"\d+", v))

    return bool(found) and parts(found) > parts(than)


def available(store: SettingsStore) -> str | None:
    """The newer version to tell people about, if there is one."""
    found = store["latest_version"]
    return found if store["update_check"] and newer(found) else None


class CannotLook(RuntimeError):
    """The message is written for people."""


async def newest(http: httpx.AsyncClient | None = None) -> str:
    """The version on GitHub right now."""
    try:
        if http is not None:
            r = await http.get(URL)
        else:
            async with httpx.AsyncClient(timeout=15) as client:
                r = await client.get(URL)
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise CannotLook("GitHub did not answer") from e
    m = _VERSION.search(r.text)
    if not m:
        raise CannotLook("The version on GitHub could not be read")
    return m.group(1)


async def check(sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore, http: httpx.AsyncClient | None = None) -> str | None:
    """The newer version, or None when this is the newest. Remembers it, and notes it in the log once."""
    found = await newest(http)
    if not newer(found):
        return None
    if found != store["latest_version"]:
        await store.update({"latest_version": found})
        await Journal(sessionmaker).note(f"TransArr {found} is out", "Press Pull and redeploy in Portainer, or run docker compose pull and docker compose up -d.", "tasks")
    return found


async def ready(version: str, http: httpx.AsyncClient | None = None) -> bool:
    """Can this version be downloaded yet? GitHub needs some minutes to build it after the number changed."""
    kinds = "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json"

    async def digests(client: httpx.AsyncClient) -> list[str | None]:
        r = await client.get(f"https://ghcr.io/token?scope=repository:{IMAGE}:pull")
        r.raise_for_status()
        headers = {"Authorization": f"Bearer {r.json()['token']}", "Accept": kinds}
        out = []
        for tag in (version, "latest"):  # the stack asks for "latest"
            r = await client.head(f"https://ghcr.io/v2/{IMAGE}/manifests/{tag}", headers=headers)
            out.append(r.headers.get("docker-content-digest") if r.status_code == 200 else None)
        return out

    try:
        if http is not None:
            mine, latest = await digests(http)
        else:
            async with httpx.AsyncClient(timeout=15) as client:
                mine, latest = await digests(client)
    except (httpx.HTTPError, KeyError, ValueError) as e:
        raise CannotLook("GitHub did not answer") from e
    return mine is not None and mine == latest


# ============================================================================ updating through Portainer
class CannotUpdate(RuntimeError):
    """The message is written for people."""


class NotYet(CannotUpdate):
    """Nothing is wrong; later it will work."""


def at_home(url: str) -> bool:
    """An address inside the house, where Portainer signs its own certificate."""
    host = urlsplit(url).hostname or ""
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback
    except ValueError:
        return "." not in host or host.endswith((".local", ".lan", ".home", ".internal", ".home.arpa"))


class Updater:
    WAIT = 15 * 60  # seconds a slow line may take to download and start the new version
    KEEP = 3  # backups made before an update

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], store: SettingsStore,
                 make_backup: Callable[[], Awaitable[None]], http: httpx.AsyncClient | None = None):
        self.sessionmaker = sessionmaker
        self.store = store
        self.make_backup = make_backup
        self.http = http
        self.journal = Journal(sessionmaker)
        self._lock = asyncio.Lock()
        self._watch: asyncio.Task | None = None

    # ------------------------------------------------------------------ looking
    async def check(self) -> dict:
        """What a person sees after pressing Check for updates. ready is None when there is nothing to press."""
        found = await check(self.sessionmaker, self.store, self.http)
        can = await ready(found, self.http) if found and self.store["update_hook"] else None
        return {"version": __version__, "update": found, "ready": can}

    async def look(self) -> str:
        """The look once a day and when TransArr is opened; installs too when that is switched on. No answer is not worth more than a line in Tasks."""
        try:
            found = await check(self.sessionmaker, self.store, self.http)
        except CannotLook as e:
            return f"{e}, trying again later"
        if not found:
            return "You have the newest version"
        if not (self.store["update_auto"] and self.store["update_hook"]) or self.store["update_failed"] == found:
            return f"Version {found} is out"
        try:
            await self.start()
        except NotYet as e:
            return f"Version {found} is out. {e}"
        except CannotUpdate as e:
            await self._failed(found, str(e))
            return f"Version {found} is out, but could not be installed"
        return f"Updating to {found}"

    # ------------------------------------------------------------------ Portainer
    async def _ask(self, method: str, url: str) -> httpx.Response:
        if self.http is not None:
            return await self.http.request(method, url)
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                return await client.request(method, url)
        except httpx.ConnectError as e:
            if "CERTIFICATE_VERIFY_FAILED" not in str(e) or not at_home(url):
                raise
        async with httpx.AsyncClient(timeout=30, verify=False) as client:  # noqa: S501 - its own certificate, at home
            return await client.request(method, url)

    async def test_link(self, link: str) -> None:
        """Is there a Portainer at this address? Its webhook can't be tried without updating."""
        base = link.split("/api/stacks/webhooks/")[0]
        try:
            for path in ("/api/system/status", "/api/status"):  # the second for older versions
                r = await self._ask("GET", base + path)
                if r.status_code == 200 and "Version" in r.text:
                    return
        except httpx.HTTPError as e:
            raise CannotUpdate("Portainer did not answer at that address. Use the address of your NAS, not localhost, and check the port.") from e
        raise CannotUpdate("Something answered at that address, but it isn't Portainer. Copy the link again from the stack's page.")

    async def _call_hook(self) -> None:
        try:
            r = await self._ask("POST", self.store["update_hook"])
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.UnsupportedProtocol, httpx.InvalidURL) as e:
            raise CannotUpdate("Portainer did not answer. Check that it is running and that the link is still right.") from e
        except httpx.HTTPError:
            return  # it took the call; older versions only answer when they are done, and by then we are gone
        if r.status_code == 404:
            raise CannotUpdate("Portainer doesn't know this link any more. Copy it again from the stack's page.")
        if r.status_code == 409:
            raise CannotUpdate("Portainer can't update this stack right now. Wait a few minutes, then try again.")
        if not r.is_success:
            raise CannotUpdate(f"Portainer refused the update (error {r.status_code}). Open the stack in Portainer to see why.")

    # ------------------------------------------------------------------ updating
    async def start(self) -> str:
        """Back up, then ask Portainer for the newest version. Returns that version."""
        if self._lock.locked() or self.store["update_pending"]:
            raise NotYet("An update is already on its way.")
        async with self._lock:
            if not self.store["update_hook"]:
                raise CannotUpdate("Add the link from Portainer first, under Update with one button.")
            try:
                found = await check(self.sessionmaker, self.store, self.http)
                if not found:
                    raise NotYet("You have the newest version.")
                if not await ready(found, self.http):
                    raise NotYet("GitHub is still building it. Try again in a few minutes.")
            except CannotLook as e:
                raise NotYet(f"{e}. Try again in a few minutes.") from e
            try:
                await self.make_backup()
            except Exception as e:  # noqa: BLE001
                log.exception("no backup before the update")
                raise CannotUpdate("The backup before the update could not be made, so nothing was changed. Check that the config folder has room.") from e
            await self.store.update({"update_pending": found, "update_failed": "", "update_problem": ""})
            try:
                await self._call_hook()
            except Exception:  # being stopped meanwhile is not a failure: that is the update arriving
                await self.store.update({"update_pending": ""})
                raise
            await self.journal.note(f"Updating to {found}", "Portainer downloads it and starts TransArr again.", "tasks")
            self._watch = asyncio.create_task(self._still_here(found))
            return found

    BY_HAND = "Open the stack in Portainer and press Pull and redeploy, with Re-pull image on. If that fails too, it says why."

    async def _still_here(self, version: str) -> None:
        await asyncio.sleep(self.WAIT)
        await self._failed(version, f"Portainer was asked for it {self.WAIT // 60} minutes ago, and this is still {__version__}. {self.BY_HAND}")

    async def _failed(self, version: str, why: str) -> None:
        await self.store.update({"update_pending": "", "update_failed": version, "update_problem": why})
        await self.journal.fail(Problem(f"The update to {version} did not work", why, "system", key="update"), "tasks")

    async def settle(self) -> None:
        """At the start: did the update that was asked for arrive?"""
        asked, failed = self.store["update_pending"], self.store["update_failed"]
        if asked and newer(asked):
            await self._failed(asked, f"TransArr started again, but this is still {__version__}. {self.BY_HAND}")
        elif asked or (failed and not newer(failed)):  # it arrived, now or by hand
            await self.store.update({"update_pending": "", "update_failed": "", "update_problem": ""})
            await self.journal.resolve("update")
            await self.journal.note(f"TransArr was updated to {__version__}", "Settings, About and backups says what is new.", "tasks")

    async def stop(self) -> None:
        if self._watch:
            self._watch.cancel()
            await asyncio.gather(self._watch, return_exceptions=True)
