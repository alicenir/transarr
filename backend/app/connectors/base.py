"""Shared *arr HTTP client, date/poster helpers and path remapping."""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from ..config import redact

log = logging.getLogger(__name__)

class ArrError(RuntimeError):
    pass


def parse_arr_date(value: str | None) -> datetime | None:
    if not value or value.startswith("0001-"):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def poster_of(images: list | None) -> str | None:
    for img in images or []:
        if img.get("coverType") == "poster":
            return img.get("remoteUrl") or img.get("url")
    return None


def web_picture(images: list | None, kind: str) -> str | None:
    """A picture that a browser can load from the internet: "fanart" is the wide one, "clearlogo" the title's lettering."""
    return next((u for i in images or [] if i.get("coverType") == kind and (u := i.get("remoteUrl") or "").startswith("http")), None)


class PathMapper:
    """Map paths as the *arr sees them to paths inside this container.

    Prefix match happens on whole path segments and tolerates trailing slashes and Windows
    backslashes (e.g. Radarr on Windows reporting 'D:\\Movies\\X\\X.mkv').
    """

    def __init__(self, path_from: str | None, path_to: str | None):
        self.src = self._norm(path_from) if path_from else None
        self.dst = self._norm(path_to) if path_to else None

    @staticmethod
    def _norm(p: str) -> str:
        p = p.strip().replace("\\", "/")
        p = re.sub(r"/{2,}", "/", p)
        return p.rstrip("/") or "/"

    def map(self, remote: str | None) -> str | None:
        if not remote:
            return remote
        r = self._norm(remote)
        if not self.src or self.dst is None:
            return r
        src_cmp, r_cmp = self.src, r
        if re.match(r"^[A-Za-z]:", self.src):  # Windows paths are case-insensitive
            src_cmp, r_cmp = self.src.lower(), r.lower()
        if src_cmp == "/":
            return (self.dst.rstrip("/") + r) if self.dst != "/" else r
        if r_cmp == src_cmp:
            return self.dst
        if r_cmp.startswith(src_cmp + "/"):
            rest = r[len(self.src) :]
            return (self.dst.rstrip("/") + rest) if self.dst != "/" else rest
        return r

    def unmap(self, local: str | None) -> str | None:
        return PathMapper(self.dst, self.src).map(local)

    def matches(self, remote: str | None) -> bool:
        if not remote or not self.src:
            return False
        r = self._norm(remote)
        src_cmp, r_cmp = (self.src.lower(), r.lower()) if re.match(r"^[A-Za-z]:", self.src) else (self.src, r)
        return src_cmp == "/" or r_cmp == src_cmp or r_cmp.startswith(src_cmp + "/")


class PathMappings:
    """Several mappings; the longest matching remote prefix wins. Unmatched paths pass through."""

    def __init__(self, pairs: list[tuple[str, str]] | None = None):
        self.mappers = sorted(
            (PathMapper(a, b) for a, b in (pairs or []) if a and b), key=lambda m: len(m.src or ""), reverse=True
        )

    def map(self, remote: str | None) -> str | None:
        for m in self.mappers:
            if m.matches(remote):
                return m.map(remote)
        return PathMapper._norm(remote) if remote else remote

    def unmap(self, local: str | None) -> str | None:
        for m in sorted(self.mappers, key=lambda m: len(m.dst or ""), reverse=True):
            if m.dst and local and PathMapper(m.dst, m.src).matches(local):
                return m.unmap(local)
        return local


class ArrClient:
    api_prefix = "/api/v3"
    key_header = "X-Api-Key"

    def __init__(self, base_url: str, api_key: str | None, client: httpx.AsyncClient | None = None, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key or ""
        self.client = client or httpx.AsyncClient(timeout=timeout)
        self._own = client is None

    def _url(self, path: str) -> str:
        return f"{self.base_url}{self.api_prefix}{path}"

    async def request(self, method: str, path: str, *, params: dict | None = None, json: Any = None, attempts: int = 3) -> Any:
        headers = {self.key_header: self.api_key, "Accept": "application/json", **self._headers()}
        last: Exception | None = None
        for i in range(attempts):
            try:
                resp = await self.client.request(method, self._url(path), params=params, json=json, headers=headers)
            except httpx.TransportError as e:
                last = ArrError(f"{method} {path}: {type(e).__name__}")
                await asyncio.sleep(0.5 * (2**i))
                continue
            if resp.status_code >= 500:
                last = ArrError(f"{method} {path}: HTTP {resp.status_code}")
                await asyncio.sleep(0.5 * (2**i))
                continue
            if resp.status_code in (401, 403):
                raise ArrError(f"{method} {path}: unauthorized (check API key)")
            if resp.status_code >= 400:
                raise ArrError(redact(f"{method} {path}: HTTP {resp.status_code} {resp.text[:200]}"))
            if not resp.content:
                return None
            try:
                return resp.json()
            except ValueError:
                return resp.text
        raise last or ArrError(f"{method} {path}: failed")

    def _headers(self) -> dict:
        return {}

    async def get(self, path: str, **params: Any) -> Any:
        return await self.request("GET", path, params=params or None)

    async def system_status(self) -> dict:
        return await self.get("/system/status")

    async def aclose(self) -> None:
        if self._own:
            await self.client.aclose()
