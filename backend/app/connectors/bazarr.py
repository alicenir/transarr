"""Bazarr connector: tell Bazarr to rescan after we write a subtitle, so it doesn't fetch one too."""
from __future__ import annotations

from .base import ArrClient


class BazarrClient(ArrClient):
    api_prefix = "/api"
    key_header = "X-API-KEY"

    async def system_status(self) -> dict:
        data = await self.get("/system/status")
        return (data or {}).get("data", data) or {}

    async def scan_movie(self, radarr_id: int) -> None:
        await self.request("PATCH", "/movies", params={"radarrid": radarr_id, "action": "scan-disk"})

    async def scan_series(self, series_id: int) -> None:
        await self.request("PATCH", "/series", params={"seriesid": series_id, "action": "scan-disk"})
