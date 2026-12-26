"""Runtime settings edited in the UI: typed defaults, validation, encrypted secrets, change events.

Values are cached in memory (loaded at startup) so hot paths never hit the database; writes go
through ``SettingsStore.update`` which validates, persists and notifies listeners.
"""
from __future__ import annotations

import json
import re
import logging
import secrets as pysecrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from croniter import croniter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from . import languages
from .config import decrypt_secret, encrypt_secret, mask_secret
from .models import Setting

log = logging.getLogger(__name__)


class SettingError(ValueError):
    pass


@dataclass(frozen=True)
class Spec:
    default: Any
    kind: str  # bool|int|float|str|secret|cron|lang|langs|choice|url
    choices: tuple[str, ...] = ()
    min: float | None = None
    max: float | None = None


SPECS: dict[str, Spec] = {
    # --- connections
    "radarr_url": Spec("", "url"),
    "radarr_api_key": Spec("", "secret"),
    "sonarr_url": Spec("", "url"),
    "sonarr_api_key": Spec("", "secret"),
    "bazarr_url": Spec("", "url"),
    "bazarr_api_key": Spec("", "secret"),
    "plex_url": Spec("", "url"),
    "plex_api_key": Spec("", "secret"),  # the X-Plex-Token
    "jellyfin_url": Spec("", "url"),
    "jellyfin_api_key": Spec("", "secret"),
    "emby_url": Spec("", "url"),
    "emby_api_key": Spec("", "secret"),
    "radarr_default_include": Spec(True, "bool"),
    "sonarr_default_include": Spec(True, "bool"),
    "skip_unmonitored": Spec(True, "bool"),
    # --- folders TransArr looks through itself (folders.py); there are none until a person adds one
    "folders_schedule": Spec("*/15 * * * *", "cron"),
    "folders_held": Spec([], "names"),
    "tmdb_api_key": Spec("", "secret"),  # posters and proper titles for them
    # --- languages
    "source_languages": Spec(["en"], "langs"),
    "target_languages": Spec(["he"], "langs"),
    "first_target_only": Spec(False, "bool"),
    # --- subtitle output
    "output_format": Spec("srt", "choice", ("srt", "ass")),
    "rtl_mode": Spec("strong", "choice", ("strong", "standard", "plain", "flipped")),
    "write_bom": Spec(False, "bool"),
    "max_line_chars": Spec(42, "int", min=20, max=80),
    "max_lines": Spec(2, "int", min=1, max=4),
    "subtitle_tag": Spec("", "str"),
    "add_credit": Spec(False, "bool"),  # "Translated by TransArr with <model>" at the start
    "check_timing": Spec(True, "bool"),  # compare the source subtitle with the sound before paying for a translation
    "match_track": Spec(True, "bool"),  # take exact times from a track inside the video in the same language (align.py)
    "sdh_mode": Spec("translate", "choice", ("translate", "strip_tags", "skip")),
    "prefer_non_sdh_source": Spec(True, "bool"),
    "use_embedded_subtitles": Spec(True, "bool"),
    "count_embedded_targets": Spec(False, "bool"),  # a target-language track inside the video counts as translated
    # --- automation
    # an empty schedule means "only when I ask"
    "movies_schedule": Spec("0 */6 * * *", "cron"),
    "shows_schedule": Spec("0 */6 * * *", "cron"),
    "leftovers_mode": Spec("ask", "choice", ("ask", "delete")),
    # titles that vanished in one go and are kept until the user confirms (first names, then blanks)
    "movies_held": Spec([], "names"),
    "shows_held": Spec([], "names"),
    "automation_enabled": Spec(False, "bool"),
    "automation_schedule": Spec("15 * * * *", "cron"),
    "max_translations_per_run": Spec(10, "int", min=1, max=500),
    "movie_delay_hours": Spec(6, "int", min=0, max=24 * 60),
    "show_delay_hours": Spec(6, "int", min=0, max=24 * 60),
    # --- translating
    "context_level": Spec("scene", "choice", ("quick", "scene", "full")),
    "queue_paused": Spec(False, "bool"),
    # --- quality
    "batch_size": Spec(25, "int", min=10, max=50),
    "context_before": Spec(3, "int", min=0, max=10),
    "context_after": Spec(2, "int", min=0, max=10),
    "primary_retries": Spec(2, "int", min=0, max=5),
    "fallback_retries": Spec(1, "int", min=0, max=5),
    "proofread_enabled": Spec(False, "bool"),
    "leak_threshold": Spec(0.45, "float", min=0.05, max=0.95),
    "custom_instructions": Spec("", "str"),
    # --- security
    "auth_enabled": Spec(False, "bool"),
    "reset_by_message": Spec(False, "bool"),  # a temporary password also goes to Telegram and Discord
    "register_open": Spec(False, "bool"),  # the sign-in page offers an account; a user still has to let the person in
    "mail_host": Spec("", "str"),
    "mail_port": Spec(465, "int", min=1, max=65535),
    "mail_security": Spec("tls", "choice", ("tls", "starttls", "none")),
    "mail_username": Spec("", "str"),
    "mail_password": Spec("", "secret"),
    "mail_from": Spec("", "str"),  # empty = the username
    "login_pictures": Spec(True, "bool"),  # anyone who opens the sign-in page sees a title of the library
    "api_key": Spec("", "secret"),
    # --- notifications
    "notify_telegram_token": Spec("", "secret"),
    "notify_telegram_chat": Spec("", "str"),
    "notify_discord_webhook": Spec("", "secret"),
    "notify_done": Spec(True, "bool"),
    "notify_batch_titles": Spec(False, "bool"),  # inside a bulk translation, only the summary unless this is on
    "notify_failed": Spec(True, "bool"),
    "notify_problems": Spec(True, "bool"),
    "notify_batches": Spec(True, "bool"),
    "notify_sample_line": Spec(True, "bool"),
    "notify_budget": Spec(True, "bool"),
    "notify_watch": Spec(True, "bool"),  # Watch now: the first part is ready
    "notify_watch_limit": Spec(True, "bool"),  # Watch now: what is on was not started, the limit a day is reached
    "public_url": Spec("", "url"),  # how people reach TransArr, for links in messages
    # --- budget (off by default)
    "budget_enabled": Spec(False, "bool"),
    "budget_usd": Spec(10.0, "float", min=0.5, max=100000),
    "budget_warn_pct": Spec(80, "int", min=10, max=100),
    "budget_stops": Spec("automatic", "choice", ("automatic", "everything")),
    # --- subtitles from the sound, for titles with none: off | ask (a button on the title) | auto (automation too)
    "listen_mode": Spec("off", "choice", ("off", "ask", "auto")),
    "listen_url": Spec("", "url"),  # empty: the first OpenAI service; else any address that answers like OpenAI
    "listen_api_key": Spec("", "secret"),
    "listen_model": Spec("whisper-1", "str"),
    "listen_price": Spec(0.006, "float", min=0, max=1),  # dollars per minute of sound
    # --- half-price batch jobs (OpenAI, Anthropic, Gemini): off|automatic|everything
    "batch_api": Spec("off", "choice", ("off", "automatic", "everything")),
    # --- watching next first: what people are about to watch goes to the front of automation
    "next_enabled": Spec(False, "bool"),
    "next_plex": Spec(True, "bool"),
    "next_jellyfin": Spec(True, "bool"),
    "next_emby": Spec(True, "bool"),
    "next_requests": Spec(True, "bool"),
    "next_episodes_ahead": Spec(2, "int", min=1, max=10),
    "next_request_days": Spec(14, "int", min=1, max=90),
    "overseerr_url": Spec("", "url"),
    "overseerr_api_key": Spec("", "secret"),
    # --- watch now (beta): the part someone is about to watch first. off | ask (a button) | auto (also when something is on)
    "watch_mode": Spec("ask", "choice", ("off", "ask", "auto")),
    "watch_minutes": Spec(10, "int", min=3, max=60),  # of film, translated before it is saved
    "watch_at_once": Spec(8, "int", min=2, max=20),  # requests to the AI service while someone waits; its own number may be lower
    "watch_per_day": Spec(5, "int", min=1, max=50),  # started by themselves
    "watch_reload": Spec(False, "bool"),  # Jellyfin or Emby starts the video again at the same second to load the subtitle
    "watch_stop": Spec(False, "bool"),  # Plex stops the video and says that the subtitle is ready
    "watch_next": Spec(False, "bool"),  # while an episode is on, the next ones are translated
    "watch_next_count": Spec(1, "int", min=1, max=3),
    # --- say which model is the best quality, the best value and the cheapest
    "recommend_enabled": Spec(True, "bool"),
    # --- try one scene with several services, side by side, or as a blind test
    "compare_enabled": Spec(True, "bool"),
    # --- suggest Names and terms from the lines you correct
    "learn_enabled": Spec(True, "bool"),
    "learn_min_count": Spec(2, "int", min=2, max=20),
    # --- a subtitle made by a person turns up after ours: off|ask|human
    "human_arrival": Spec("off", "choice", ("off", "ask", "human")),
    # --- a better copy of the video arrived: does our subtitle still fit? off|check|fix
    "upgrade_check": Spec("off", "choice", ("off", "check", "fix")),
    # --- he.forced.srt from en.forced.srt: lines spoken in a third language (off by default)
    "forced_enabled": Spec(False, "bool"),
    # --- a second file with both languages (off by default)
    "dual_enabled": Spec(False, "bool"),
    "dual_original_on_top": Spec(False, "bool"),
    # --- subtitle files that were replaced, changed or deleted are kept for a while, to put back
    "undo_enabled": Spec(True, "bool"),
    "undo_days": Spec(30, "int", min=1, max=365),
    # --- look through the translated files that are already there (free, changes nothing by itself)
    "checkup_enabled": Spec(True, "bool"),
    "checkup_marks": Spec(False, "bool"),  # also list files without direction marks
    "checkup_timing": Spec(False, "bool"),  # also compare them with the sound, some every night
    # --- a note when a newer version is on GitHub
    "update_check": Spec(True, "bool"),
    "latest_version": Spec("", "str"),  # what the last look found
    "notes_seen": Spec("", "str"),  # internal: the version whose release notes were opened
    # --- updating from here: Portainer's webhook of this stack (empty: only a note, you update yourself)
    "update_hook": Spec("", "secret"),
    "update_auto": Spec(False, "bool"),  # also without pressing the button
    "update_pending": Spec("", "str"),  # internal: the version Portainer was asked for
    "update_failed": Spec("", "str"),  # internal: the version that did not arrive, not tried again by itself
    "update_problem": Spec("", "str"),  # internal: why, for the About page
    # --- backups
    "backup_enabled": Spec(True, "bool"),
    "backup_schedule": Spec("0 4 * * 0", "cron"),
    "backup_keep": Spec(4, "int", min=1, max=60),
    # --- look
    "ui_theme": Spec("dim", "choice", ("dim", "dark", "black")),
    # --- internal
    "onboarding_done": Spec(False, "bool"),
    "sync_level": Spec(0, "int", min=0, max=1000),  # what the last library sync knew to read; see tasks.SYNC_LEVEL
}

# only this shape is ever called, so the setting can't be used to reach other addresses
PORTAINER_HOOK = re.compile(r"https?://[\w.\-\[\]:]+(?:/[\w.\-]+)*/api/stacks/webhooks/[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
SECRET_KEYS = {k for k, s in SPECS.items() if s.kind == "secret"}
Listener = Callable[[set[str]], Awaitable[None]]


def _validate(key: str, value: Any) -> Any:
    spec = SPECS.get(key)
    if spec is None:
        raise SettingError(f"unknown setting {key!r}")
    k = spec.kind
    try:
        if k == "bool":
            if isinstance(value, str):
                value = value.strip().lower() in ("1", "true", "yes", "on")
            return bool(value)
        if k in ("int", "float"):
            num = int(value) if k == "int" else float(value)
            if spec.min is not None and num < spec.min:
                raise SettingError(f"{key} must be ≥ {spec.min:g}")
            if spec.max is not None and num > spec.max:
                raise SettingError(f"{key} must be ≤ {spec.max:g}")
            return num
    except (TypeError, ValueError) as e:
        if isinstance(e, SettingError):
            raise
        raise SettingError(f"{key}: expected a number") from e
    if k in ("str", "secret", "url"):
        value = "" if value is None else str(value).strip()
        if k == "url" and value:
            if not value.startswith(("http://", "https://")):
                raise SettingError(f"{key}: must start with http:// or https://")
            value = value.rstrip("/")
        if key == "notify_discord_webhook" and value and not re.match(r"https://[\w.-]+/api/webhooks/\d+/[\w-]+", value):
            raise SettingError("This isn't a Discord webhook. Copy it from the channel's settings, under Integrations, Webhooks.")
        if key == "update_hook" and value and not PORTAINER_HOOK.fullmatch(value):
            raise SettingError("This isn't the webhook of a Portainer stack. Copy it from the stack's page, under GitOps updates, Webhook.")
        if key == "notify_telegram_chat" and value and not re.fullmatch(r"-?\d+|@\w{4,}", value):
            raise SettingError("A chat is a number such as 123456789, or @channelname.")
        if key == "mail_host" and value and not re.fullmatch(r"[\w.:\[\]-]+", value):
            raise SettingError("This isn't the address of a mail server. It looks like smtp.example.com.")
        if key == "mail_from" and value and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise SettingError("The address TransArr sends from isn't an email address.")
        if key == "subtitle_tag" and value and not value.replace("-", "").replace("_", "").isalnum():
            raise SettingError("subtitle_tag: letters, digits, - and _ only")
        return value
    if k == "cron":
        value = str(value or "").strip()
        if value and not croniter.is_valid(value):
            raise SettingError(f"{key}: not a valid cron expression")
        return value
    if k == "choice":
        if value not in spec.choices:
            raise SettingError(f"{key}: must be one of {', '.join(spec.choices)}")
        return value
    if k == "names":
        if not isinstance(value, list):
            raise SettingError(f"{key}: expected a list")
        return [str(v)[:300] for v in value][:20000]
    if k == "langs":
        if not isinstance(value, list):
            raise SettingError(f"{key}: expected a list")
        out: list[str] = []
        for v in value:
            code = languages.normalize(v)
            if not code:
                raise SettingError(f"{key}: unknown language {v!r}")
            if code not in out:
                out.append(code)
        if key == "target_languages" and not out:
            raise SettingError("pick at least one target language")
        return out
    raise SettingError(f"{key}: unsupported kind {k}")  # pragma: no cover


class SettingsStore:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]):
        self.sessionmaker = sessionmaker
        self._values: dict[str, Any] = {k: s.default for k, s in SPECS.items()}
        self._listeners: list[Listener] = []

    # ------------------------------------------------------------------ reading
    def get(self, key: str) -> Any:
        if key not in SPECS:
            raise KeyError(key)
        v = self._values.get(key, SPECS[key].default)
        return list(v) if isinstance(v, list) else v

    def __getitem__(self, key: str) -> Any:
        return self.get(key)

    def snapshot(self) -> dict[str, Any]:
        return {k: self.get(k) for k in SPECS}

    def public(self) -> dict[str, Any]:
        """For the API: secrets become {'set': bool, 'masked': '••••abcd'}."""
        out: dict[str, Any] = {}
        for k in SPECS:
            v = self.get(k)
            out[k] = {"set": bool(v), "masked": mask_secret(v)} if k in SECRET_KEYS else v
        return out

    # ------------------------------------------------------------------ persistence
    async def load(self) -> None:
        async with self.sessionmaker() as session:
            rows = (await session.execute(select(Setting))).scalars().all()
        stored = {r.key for r in rows}
        for row in rows:
            if row.key == "sync_schedule" and not stored & {"movies_schedule", "shows_schedule"}:
                old = _validate("movies_schedule", json.loads(row.value))  # one schedule for both, before v3
                self._values["movies_schedule"] = self._values["shows_schedule"] = old
            if row.key not in SPECS:
                continue
            try:
                raw = json.loads(row.value)
                if row.key in SECRET_KEYS:
                    raw = decrypt_secret(raw) or ""
                self._values[row.key] = _validate(row.key, raw)
            except Exception as e:  # noqa: BLE001
                log.warning("ignoring stored setting %s: %s", row.key, e)
        if not self._values.get("api_key"):
            await self.update({"api_key": pysecrets.token_hex(16)})

    async def update(self, changes: dict[str, Any]) -> set[str]:
        """Validate all first (all-or-nothing), then persist. Returns the keys that changed."""
        clean = {k: _validate(k, v) for k, v in changes.items()}
        changed = {k for k, v in clean.items() if self._values.get(k) != v}
        if not changed:
            return set()
        async with self.sessionmaker() as session:
            for k in changed:
                v = clean[k]
                stored = encrypt_secret(v) if (k in SECRET_KEYS and v) else v
                await session.merge(Setting(key=k, value=json.dumps(stored, ensure_ascii=False)))
            await session.commit()
        self._values.update({k: clean[k] for k in changed})
        for fn in list(self._listeners):
            try:
                await fn(changed)
            except Exception:  # noqa: BLE001
                log.exception("settings listener failed")
        return changed

    def on_change(self, fn: Listener) -> None:
        self._listeners.append(fn)

    # ------------------------------------------------------------------ helpers
    def radarr_configured(self) -> bool:
        return bool(self.get("radarr_url") and self.get("radarr_api_key"))

    def sonarr_configured(self) -> bool:
        return bool(self.get("sonarr_url") and self.get("sonarr_api_key"))

    def bazarr_configured(self) -> bool:
        return bool(self.get("bazarr_url") and self.get("bazarr_api_key"))
