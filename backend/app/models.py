"""ORM models. Source of truth for the SQLite schema."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ============================================================================ settings / services
class Setting(Base):
    """Runtime settings edited in the UI (key/value, JSON-encoded values)."""

    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text)  # JSON; secrets are Fernet tokens inside a JSON string
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Service(Base):
    """A translation service instance. Ordered by ``position``: 0 = primary, rest = fallbacks."""

    __tablename__ = "services"
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(30))  # openai|anthropic|gemini|deepseek|mistral|xai|openai_compat
    name: Mapped[str] = mapped_column(String(100))
    position: Mapped[int] = mapped_column(Integer, default=0, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    model: Mapped[str] = mapped_column(String(200))
    base_url: Mapped[str | None] = mapped_column(String(500))
    api_key_enc: Mapped[str | None] = mapped_column(Text)
    max_concurrency: Mapped[int] = mapped_column(Integer, default=2)
    rpm_limit: Mapped[int] = mapped_column(Integer, default=60)
    cost_per_1m_in: Mapped[float] = mapped_column(Float, default=0.0)
    cost_per_1m_out: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PathMapping(Base):
    """'/data/movies' as Radarr sees it  ->  '/media/movies' inside this container."""

    __tablename__ = "path_mappings"
    id: Mapped[int] = mapped_column(primary_key=True)
    remote_prefix: Mapped[str] = mapped_column(String(500))
    local_prefix: Mapped[str] = mapped_column(String(500))


# ============================================================================ library
class Movie(Base):
    __tablename__ = "movies"
    id: Mapped[int] = mapped_column(primary_key=True)
    radarr_id: Mapped[int] = mapped_column(Integer, unique=True)
    title: Mapped[str] = mapped_column(String(500))
    sort_title: Mapped[str] = mapped_column(String(500), index=True)
    year: Mapped[int | None] = mapped_column(Integer)
    tmdb_id: Mapped[int | None] = mapped_column(Integer)
    imdb_id: Mapped[str | None] = mapped_column(String(20))
    poster_url: Mapped[str | None] = mapped_column(String(1000))
    monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    remote_path: Mapped[str | None] = mapped_column(String(1000))  # as Radarr reports it
    file_path: Mapped[str | None] = mapped_column(String(1000))  # local, after path mapping
    file_size: Mapped[int | None] = mapped_column(Integer)
    file_mtime: Mapped[float | None] = mapped_column(Float)
    file_missing: Mapped[bool] = mapped_column(Boolean, default=False)  # Radarr has it, we can't see it
    include: Mapped[bool] = mapped_column(Boolean, default=True)
    delay_hours: Mapped[int | None] = mapped_column(Integer)  # overrides the global delay
    added_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scan_sig: Mapped[str | None] = mapped_column(String(200))  # video size:mtime when last probed
    scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    subtitles: Mapped[list[Subtitle]] = relationship(
        back_populates="movie", cascade="all, delete-orphan", passive_deletes=True, lazy="selectin"
    )


class Show(Base):
    __tablename__ = "shows"
    id: Mapped[int] = mapped_column(primary_key=True)
    sonarr_id: Mapped[int] = mapped_column(Integer, unique=True)
    title: Mapped[str] = mapped_column(String(500))
    sort_title: Mapped[str] = mapped_column(String(500), index=True)
    year: Mapped[int | None] = mapped_column(Integer)
    tvdb_id: Mapped[int | None] = mapped_column(Integer)
    poster_url: Mapped[str | None] = mapped_column(String(1000))
    monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    remote_path: Mapped[str | None] = mapped_column(String(1000))
    include: Mapped[bool] = mapped_column(Boolean, default=True)
    delay_hours: Mapped[int | None] = mapped_column(Integer)
    added_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    seasons: Mapped[list[Season]] = relationship(
        back_populates="show", cascade="all, delete-orphan", passive_deletes=True, order_by="Season.number"
    )


class Season(Base):
    __tablename__ = "seasons"
    id: Mapped[int] = mapped_column(primary_key=True)
    show_id: Mapped[int] = mapped_column(ForeignKey("shows.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer)
    monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    include: Mapped[bool] = mapped_column(Boolean, default=True)

    show: Mapped[Show] = relationship(back_populates="seasons")
    __table_args__ = (UniqueConstraint("show_id", "number", name="uq_season"),)


class Episode(Base):
    __tablename__ = "episodes"
    id: Mapped[int] = mapped_column(primary_key=True)
    sonarr_id: Mapped[int] = mapped_column(Integer, unique=True)
    show_id: Mapped[int] = mapped_column(ForeignKey("shows.id", ondelete="CASCADE"), index=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("seasons.id", ondelete="CASCADE"), index=True)
    season_number: Mapped[int] = mapped_column(Integer)
    episode_number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str | None] = mapped_column(String(500))
    air_date: Mapped[str | None] = mapped_column(String(20))
    monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    remote_path: Mapped[str | None] = mapped_column(String(1000))
    file_path: Mapped[str | None] = mapped_column(String(1000))
    file_size: Mapped[int | None] = mapped_column(Integer)
    file_mtime: Mapped[float | None] = mapped_column(Float)
    file_missing: Mapped[bool] = mapped_column(Boolean, default=False)
    include: Mapped[bool] = mapped_column(Boolean, default=True)
    added_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scan_sig: Mapped[str | None] = mapped_column(String(200))
    scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    subtitles: Mapped[list[Subtitle]] = relationship(
        back_populates="episode", cascade="all, delete-orphan", passive_deletes=True, lazy="selectin"
    )


class Subtitle(Base):
    """A subtitle we found for a movie/episode: a sidecar file or an embedded text stream."""

    __tablename__ = "subtitles"
    id: Mapped[int] = mapped_column(primary_key=True)
    movie_id: Mapped[int | None] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"), index=True)
    episode_id: Mapped[int | None] = mapped_column(ForeignKey("episodes.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # sidecar|embedded|image (embedded bitmap, not usable)
    path: Mapped[str] = mapped_column(String(1000))  # file path, or 'video.mkv::stream=N'
    lang: Mapped[str | None] = mapped_column(String(15), index=True)
    caption: Mapped[str] = mapped_column(String(10), default="none")  # none|sdh|forced
    fmt: Mapped[str | None] = mapped_column(String(15))  # srt|ass|vtt|subrip|hdmv_pgs_subtitle...
    title: Mapped[str | None] = mapped_column(String(300))
    created_by_us: Mapped[bool] = mapped_column(Boolean, default=False)
    valid: Mapped[bool] = mapped_column(Boolean, default=True)  # labelled language matches its script

    movie: Mapped[Movie | None] = relationship(back_populates="subtitles")
    episode: Mapped[Episode | None] = relationship(back_populates="subtitles")


# ============================================================================ translation
class TranslationRequest(Base):
    __tablename__ = "translation_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    media_type: Mapped[str] = mapped_column(String(10))  # movie|episode|file
    movie_id: Mapped[int | None] = mapped_column(ForeignKey("movies.id", ondelete="SET NULL"), index=True)
    episode_id: Mapped[int | None] = mapped_column(ForeignKey("episodes.id", ondelete="SET NULL"), index=True)
    title: Mapped[str] = mapped_column(String(600))
    source_path: Mapped[str] = mapped_column(String(1000))  # sidecar path or 'video::stream=N'
    source_lang: Mapped[str | None] = mapped_column(String(15))
    target_lang: Mapped[str] = mapped_column(String(15))
    output_path: Mapped[str] = mapped_column(String(1000), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    trigger: Mapped[str] = mapped_column(String(15), default="manual")  # manual|automation|webhook|api
    options_json: Mapped[str | None] = mapped_column(Text)  # {"sdh_mode": ...}
    progress: Mapped[int] = mapped_column(Integer, default=0)
    total_lines: Mapped[int] = mapped_column(Integer, default=0)
    done_lines: Mapped[int] = mapped_column(Integer, default=0)
    flagged_lines: Mapped[int] = mapped_column(Integer, default=0)
    detected_lang: Mapped[str | None] = mapped_column(String(15))
    secondary_langs_json: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    lines: Mapped[list[TranslationLine]] = relationship(
        back_populates="request", cascade="all, delete-orphan", passive_deletes=True, order_by="TranslationLine.position"
    )


class TranslationLine(Base):
    """One subtitle cue of a request: source, translation and how it got there."""

    __tablename__ = "translation_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("translation_requests.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    start_ms: Mapped[int] = mapped_column(Integer)
    end_ms: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(Text)
    target: Mapped[str | None] = mapped_column(Text)
    prefix: Mapped[str] = mapped_column(String(300), default="")  # ASS positioning override
    style: Mapped[str] = mapped_column(String(100), default="Default")
    detected_lang: Mapped[str | None] = mapped_column(String(15))
    is_secondary: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(15), default="pending")  # pending|ok|retried|flagged|passthrough|edited
    flag_reason: Mapped[str | None] = mapped_column(String(200))
    warnings: Mapped[str | None] = mapped_column(String(200))
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    service_name: Mapped[str | None] = mapped_column(String(100))
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False)

    request: Mapped[TranslationRequest] = relationship(back_populates="lines")
    __table_args__ = (
        UniqueConstraint("request_id", "position", name="uq_line_pos"),
        Index("ix_lines_req_status", "request_id", "status"),
    )


class GlossaryTerm(Base):
    """Names/terms with a fixed translation. Global, or scoped to one show/movie."""

    __tablename__ = "glossary_terms"
    id: Mapped[int] = mapped_column(primary_key=True)
    show_id: Mapped[int | None] = mapped_column(ForeignKey("shows.id", ondelete="CASCADE"), index=True)
    movie_id: Mapped[int | None] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"), index=True)
    target_lang: Mapped[str | None] = mapped_column(String(15))  # None = applies to every target
    source_term: Mapped[str] = mapped_column(String(300))
    target_term: Mapped[str] = mapped_column(String(300))
    notes: Mapped[str | None] = mapped_column(String(500))
    case_sensitive: Mapped[bool] = mapped_column(Boolean, default=False)


class TranslationCache(Base):
    __tablename__ = "translation_cache"
    cache_key: Mapped[str] = mapped_column(String(64), primary_key=True)  # SHA-256 hex
    target_lang: Mapped[str] = mapped_column(String(15))
    model: Mapped[str] = mapped_column(String(200))
    translated_text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ============================================================================ system
class TaskState(Base):
    __tablename__ = "task_state"
    name: Mapped[str] = mapped_column(String(50), primary_key=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str | None] = mapped_column(String(20))  # ok|error|running
    last_message: Mapped[str | None] = mapped_column(Text)
    last_duration_ms: Mapped[int | None] = mapped_column(Integer)
    cursor_json: Mapped[str | None] = mapped_column(Text)  # automation round-robin position


class StatDaily(Base):
    __tablename__ = "stats_daily"
    date: Mapped[str] = mapped_column(String(10), primary_key=True)  # YYYY-MM-DD local
    files: Mapped[int] = mapped_column(Integer, default=0)
    lines: Mapped[int] = mapped_column(Integer, default=0)
    characters: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(100), unique=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
