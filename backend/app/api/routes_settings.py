"""Settings (auto-saved key by key), path mappings with auto-detect, and connection tests."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import redact
from ..connectors.base import ArrError
from ..connectors.bazarr import BazarrClient
from ..connectors.mediaserver import JellyfinClient, OverseerrClient, PlexClient
from ..connectors.radarr import RadarrClient
from ..connectors.sonarr import SonarrClient
from ..deps import Authed, Services, get_db, get_services
from ..models import PathMapping
from ..settings_store import SECRET_KEYS, SettingError

router = APIRouter(prefix="/api", tags=["settings"], dependencies=[Authed])


@router.get("/settings")
async def get_settings_(services: Services = Depends(get_services)):
    return services.store.public()


@router.patch("/settings")
async def patch_settings(changes: dict[str, Any], services: Services = Depends(get_services)):
    # a masked secret echoed back by the UI means "unchanged"
    clean = {k: v for k, v in changes.items() if not (k in SECRET_KEYS and isinstance(v, dict))}
    if clean.get("auth_enabled"):
        async with services.sessionmaker() as session:
            from ..services.auth import user_count

            if await user_count(session) == 0:
                raise HTTPException(422, "create a user before turning on login")
    try:
        changed = await services.store.update(clean)
    except SettingError as e:
        raise HTTPException(422, str(e)) from e
    return {"changed": sorted(changed), "settings": services.store.public()}


@router.post("/settings/api-key/regenerate")
async def regenerate_api_key(services: Services = Depends(get_services)):
    import secrets

    key = secrets.token_hex(16)
    await services.store.update({"api_key": key})
    return {"api_key": key}


@router.get("/settings/api-key")
async def reveal_api_key(services: Services = Depends(get_services)):
    """Shown once on demand in Settings → Security (the UI never stores it)."""
    return {"api_key": services.store["api_key"]}


# ============================================================================ connection tests
class ConnTest(BaseModel):
    kind: Literal["radarr", "sonarr", "bazarr", "plex", "jellyfin", "overseerr"]
    url: str | None = None  # default: saved value
    api_key: str | None = None  # default: saved value


@router.post("/connections/test")
async def test_connection(body: ConnTest, services: Services = Depends(get_services)):
    url = (body.url or services.store[f"{body.kind}_url"]).rstrip("/")
    key = body.api_key or services.store[f"{body.kind}_api_key"]
    if not url or not key:
        raise HTTPException(422, "URL and API key are required")
    cls = {"radarr": RadarrClient, "sonarr": SonarrClient, "bazarr": BazarrClient, "plex": PlexClient, "jellyfin": JellyfinClient, "overseerr": OverseerrClient}[body.kind]
    client = cls(url, key, client=services.http)
    try:
        status = await client.system_status()
        if body.kind in ("plex", "jellyfin"):
            libs = await client.libraries()  # type: ignore[attr-defined]
            shown = [lib.name for lib in libs if lib.kind in ("movies", "shows", "")]
            return {"ok": True, "version": status.get("version"), "app": status.get("appName"), "libraries": shown}
        if body.kind == "overseerr":
            return {"ok": True, "version": status.get("version"), "app": "Overseerr"}
        if body.kind == "bazarr":
            return {"ok": True, "version": status.get("bazarr_version") or status.get("version")}
        roots = await client.root_folders()  # type: ignore[attr-defined]
        return {"ok": True, "version": (status or {}).get("version"), "app": (status or {}).get("appName"), "root_folders": roots}
    except ArrError as e:
        return {"ok": False, "error": redact(str(e))}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": redact(f"{type(e).__name__}: {e}")}
    finally:
        await client.aclose()


@router.get("/connections/webhooks")
async def webhook_info(request: Request, services: Services = Depends(get_services)):
    base = str(request.base_url).rstrip("/")
    key = services.store["api_key"]
    suffix = f"?apikey={key}" if services.store["auth_enabled"] else ""
    return {
        "radarr": f"{base}/api/webhooks/radarr{suffix}",
        "sonarr": f"{base}/api/webhooks/sonarr{suffix}",
        "note": "In Radarr/Sonarr: Settings → Connect → + → Webhook, triggers 'On File Import' and 'On File Upgrade'.",
    }


# ============================================================================ path mappings
class MappingIn(BaseModel):
    remote_prefix: str = Field(min_length=1, max_length=500)
    local_prefix: str = Field(min_length=1, max_length=500)


def _mapping_view(m: PathMapping) -> dict:
    return {"id": m.id, "remote_prefix": m.remote_prefix, "local_prefix": m.local_prefix}


@router.get("/path-mappings")
async def list_mappings(session: AsyncSession = Depends(get_db)):
    return [_mapping_view(m) for m in (await session.execute(select(PathMapping).order_by(PathMapping.id))).scalars()]


@router.post("/path-mappings")
async def add_mapping(body: MappingIn, session: AsyncSession = Depends(get_db)):
    m = PathMapping(remote_prefix=body.remote_prefix.strip(), local_prefix=body.local_prefix.strip())
    session.add(m)
    await session.commit()
    return _mapping_view(m)


@router.put("/path-mappings/{mapping_id}")
async def update_mapping(mapping_id: int, body: MappingIn, session: AsyncSession = Depends(get_db)):
    m = await session.get(PathMapping, mapping_id)
    if m is None:
        raise HTTPException(404, "mapping not found")
    m.remote_prefix, m.local_prefix = body.remote_prefix.strip(), body.local_prefix.strip()
    await session.commit()
    return _mapping_view(m)


@router.delete("/path-mappings/{mapping_id}")
async def delete_mapping(mapping_id: int, session: AsyncSession = Depends(get_db)):
    m = await session.get(PathMapping, mapping_id)
    if m is not None:
        await session.delete(m)
        await session.commit()
    return {"ok": True}


@router.post("/path-mappings/detect")
async def detect_mappings(services: Services = Depends(get_services)):
    """Find where Radarr/Sonarr paths live inside the media folder; the UI offers to save the proposals."""
    return await services.library.detect_mappings()
