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


class MediaFolder(Base):
    """A folder TransArr looks through itself, for people without Radarr or Sonarr (folders.py)."""

    __tablename__ = "media_folders"
    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(String(1000), unique=True)  # inside this container
    kind: Mapped[str] = mapped_column(String(10))  # movies|shows|mixed
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    looked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state_json: Mapped[str | None] = mapped_column(Text)  # what the last look found: counts, names it couldn't read


class NameFix(Base):
    """What a person said about a name that was read wrong or not at all."""

    __tablename__ = "name_fixes"
    key: Mapped[str] = mapped_column(String(1100), primary_key=True)  # file|<path>, dir|<path> or name|<title as read>|<year>
    kind: Mapped[str | None] = mapped_column(String(10))  # movie|episode
    title: Mapped[str | None] = mapped_column(String(500))
    year: Mapped[int | None] = mapped_column(Integer)
    season: Mapped[int | None] = mapped_column(Integer)
    episode: Mapped[int | None] = mapped_column(Integer)
    tmdb_id: Mapped[int | None] = mapped_column(Integer)
    ignored: Mapped[bool] = mapped_column(Boolean, default=False)


# ============================================================================ library
# A title from a folder has no number in Radarr or Sonarr. It gets a negative one, so it can never be taken for theirs.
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
    backdrop_url: Mapped[str | None] = mapped_column(String(1000))  # wide picture, for the sign-in page
    logo_url: Mapped[str | None] = mapped_column(String(1000))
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
    # only for titles from a folder
    folder_id: Mapped[int | None] = mapped_column(Integer)
    folder_key: Mapped[str | None] = mapped_column(String(600))  # title and year as read from the name
    title_fixed: Mapped[bool] = mapped_column(Boolean, default=False)  # a person typed the title: keep it
    looked_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # last search for a poster

    @property
    def from_folder(self) -> bool:
        return self.radarr_id < 0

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
    backdrop_url: Mapped[str | None] = mapped_column(String(1000))  # wide picture, for the sign-in page
    logo_url: Mapped[str | None] = mapped_column(String(1000))
    monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    remote_path: Mapped[str | None] = mapped_column(String(1000))
    include: Mapped[bool] = mapped_column(Boolean, default=True)
    delay_hours: Mapped[int | None] = mapped_column(Integer)
    added_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # only for titles from a folder
    tmdb_id: Mapped[int | None] = mapped_column(Integer)
    folder_key: Mapped[str | None] = mapped_column(String(600))
    title_fixed: Mapped[bool] = mapped_column(Boolean, default=False)
    looked_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def from_folder(self) -> bool:
        return self.sonarr_id < 0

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
    folder_id: Mapped[int | None] = mapped_column(Integer)  # only for episodes from a folder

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
    size: Mapped[int | None] = mapped_column(Integer)  # bytes, used to estimate the number of lines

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
    wait_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # a half-price batch job is out
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("batches.id", ondelete="SET NULL"), index=True)
    queue_order: Mapped[int] = mapped_column(Integer, default=0)  # inside its batch; single requests go first
    context_level: Mapped[str] = mapped_column(String(10), default="scene")  # quick|scene|full
    video_path: Mapped[str | None] = mapped_column(String(1000))
    model: Mapped[str | None] = mapped_column(String(200))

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
    speaker: Mapped[str | None] = mapped_column(String(100))
    addressee: Mapped[str | None] = mapped_column(String(100))
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False)  # a person looked at it

    request: Mapped[TranslationRequest] = relationship(back_populates="lines")
    __table_args__ = (
        UniqueConstraint("request_id", "position", name="uq_line_pos"),
        Index("ix_lines_req_status", "request_id", "status"),
    )


class Batch(Base):
    """A bulk translation: many requests with one context level, order and spending cap."""

    __tablename__ = "batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(15), default="running", index=True)  # running|paused|done|cancelled
    paused_reason: Mapped[str | None] = mapped_column(String(15))  # user|cap|trial|service
    context_level: Mapped[str] = mapped_column(String(10), default="scene")
    cap_usd: Mapped[float | None] = mapped_column(Float)  # None = no cap
    pause_after: Mapped[int | None] = mapped_column(Integer)  # "try one title first"
    total: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Story(Base):
    """What the translator knows about a movie, a show, or one episode's plot. AI-written, user-editable."""

    __tablename__ = "stories"
    id: Mapped[int] = mapped_column(primary_key=True)
    movie_id: Mapped[int | None] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"), index=True)
    show_id: Mapped[int | None] = mapped_column(ForeignKey("shows.id", ondelete="CASCADE"), index=True)
    episode_id: Mapped[int | None] = mapped_column(ForeignKey("episodes.id", ondelete="CASCADE"), index=True)
    target_lang: Mapped[str] = mapped_column(String(15))
    summary: Mapped[str] = mapped_column(Text, default="")
    summary_edited: Mapped[bool] = mapped_column(Boolean, default=False)
    characters_json: Mapped[str] = mapped_column(Text, default="[]")
    scenes_json: Mapped[str] = mapped_column(Text, default="[]")
    register: Mapped[str] = mapped_column(String(15), default="everyday")  # everyday|slang|formal|period
    swearing: Mapped[str] = mapped_column(String(10), default="keep")  # keep|soften
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # when the AI read the subtitles
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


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
    speaker: Mapped[str | None] = mapped_column(String(100))
    addressee: Mapped[str | None] = mapped_column(String(100))
    warnings: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EditNote(Base):
    """A line a person corrected: what the AI wrote and what they made of it. Read to suggest Names and terms."""

    __tablename__ = "edit_notes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[int | None] = mapped_column(Integer, index=True)
    movie_id: Mapped[int | None] = mapped_column(Integer)
    show_id: Mapped[int | None] = mapped_column(Integer)
    target_lang: Mapped[str] = mapped_column(String(15))
    source: Mapped[str] = mapped_column(Text)
    before: Mapped[str] = mapped_column(Text)
    after: Mapped[str] = mapped_column(Text)
    used: Mapped[bool] = mapped_column(Boolean, default=False)  # added to Names and terms, or dismissed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class HumanArrival(Base):
    """A subtitle made by a person turned up for a title TransArr already translated. Ours can always be written
    again from its lines, so whichever one is kept, nothing is lost."""

    __tablename__ = "human_arrivals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    movie_id: Mapped[int | None] = mapped_column(Integer, index=True)
    episode_id: Mapped[int | None] = mapped_column(Integer, index=True)
    show_id: Mapped[int | None] = mapped_column(Integer, index=True)
    title: Mapped[str] = mapped_column(String(600))
    target_lang: Mapped[str] = mapped_column(String(15))
    our_path: Mapped[str] = mapped_column(String(1000))
    their_path: Mapped[str] = mapped_column(String(1000))
    their_sha: Mapped[str] = mapped_column(String(64))
    overwritten: Mapped[bool] = mapped_column(Boolean, default=False)  # it was saved over our file
    found_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    handled: Mapped[bool] = mapped_column(Boolean, default=False)  # reported or settled by the setting
    choice: Mapped[str | None] = mapped_column(String(10))  # human|ours|both; None = still open
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ============================================================================ system
class WrittenFile(Base):
    """A subtitle file TransArr wrote. Kept apart from the history, so ownership is never forgotten."""

    __tablename__ = "written_files"
    path: Mapped[str] = mapped_column(String(1000), primary_key=True)
    sha: Mapped[str] = mapped_column(String(64))
    target_lang: Mapped[str] = mapped_column(String(15))
    # plain numbers on purpose: they must survive the deletion of the movie or episode
    movie_id: Mapped[int | None] = mapped_column(Integer, index=True)
    episode_id: Mapped[int | None] = mapped_column(Integer, index=True)
    group_key: Mapped[str] = mapped_column(String(300), index=True)  # one row in the UI: a movie or a season
    title: Mapped[str] = mapped_column(String(600))
    kind: Mapped[str] = mapped_column(String(10))  # movie|show|file
    written_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)  # set = leftover
    reason: Mapped[str | None] = mapped_column(String(15))  # deleted|replaced


class KeptFile(Base):
    """A subtitle file as it was before it was replaced, changed or deleted. The copy is in /config/kept."""

    __tablename__ = "kept_files"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    path: Mapped[str] = mapped_column(String(1000), index=True)
    name: Mapped[str] = mapped_column(String(60))  # of the copy
    action: Mapped[str] = mapped_column(String(10))  # replaced|changed|deleted
    title: Mapped[str] = mapped_column(String(600))
    target_lang: Mapped[str] = mapped_column(String(15))
    movie_id: Mapped[int | None] = mapped_column(Integer, index=True)
    episode_id: Mapped[int | None] = mapped_column(Integer, index=True)
    by_us: Mapped[bool] = mapped_column(Boolean, default=False)
    kept_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class FileCheck(Base):
    """What the library check found in one subtitle file (checkup.py)."""

    __tablename__ = "file_checks"
    path: Mapped[str] = mapped_column(String(1000), primary_key=True)
    stamp: Mapped[str] = mapped_column(String(80))  # size and time of the file, size of the video
    title: Mapped[str] = mapped_column(String(600))
    lang: Mapped[str | None] = mapped_column(String(15))
    movie_id: Mapped[int | None] = mapped_column(Integer)
    episode_id: Mapped[int | None] = mapped_column(Integer)
    by_us: Mapped[bool] = mapped_column(Boolean, default=False)
    direction: Mapped[str] = mapped_column(String(10), default="ok")  # ok|backwards|unmarked
    timing: Mapped[str | None] = mapped_column(String(10))  # ok|off|cut|unknown, None = not listened yet
    timing_json: Mapped[str | None] = mapped_column(Text)
    dismissed: Mapped[bool] = mapped_column(Boolean, default=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LogEntry(Base):
    """The log people see. ``failure`` rows are written in plain language and carry a fix."""

    __tablename__ = "log_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    level: Mapped[str] = mapped_column(String(10), default="INFO")
    source: Mapped[str] = mapped_column(String(100), default="")
    title: Mapped[str] = mapped_column(Text)
    hint: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)
    failure: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    action: Mapped[str | None] = mapped_column(String(20))  # retry|services|connections|task|rescan
    action_ref: Mapped[str | None] = mapped_column(String(100))
    dedupe_key: Mapped[str | None] = mapped_column(String(200), index=True)


class Player(Base):
    """A screen the user tested with the Hebrew clip."""

    __tablename__ = "players"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    result: Mapped[str | None] = mapped_column(String(15))  # jumped|perfect|boxes|boxes_jumped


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


class StatTally(Base):
    """Finished translations per day, model and how they started. Kept when old history is cleared."""

    __tablename__ = "stats_tally"
    date: Mapped[str] = mapped_column(String(10), primary_key=True)  # YYYY-MM-DD local
    model: Mapped[str] = mapped_column(String(200), primary_key=True, default="")
    trigger: Mapped[str] = mapped_column(String(15), primary_key=True, default="manual")
    files: Mapped[int] = mapped_column(Integer, default=0)
    lines: Mapped[int] = mapped_column(Integer, default=0)
    flagged: Mapped[int] = mapped_column(Integer, default=0)  # lines left to check when it finished
    reused: Mapped[int] = mapped_column(Integer, default=0)  # lines that came from the cache, free
    timed: Mapped[int] = mapped_column(Integer, default=0)  # titles whose timing was corrected
    seconds: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)


class BlindTest(Base):
    """A few models translated the same lines without their names. ``winner`` stays empty until someone chose."""

    __tablename__ = "blind_tests"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    request_id: Mapped[int] = mapped_column(Integer, index=True)  # whose lines; the history may be cleared since
    title: Mapped[str] = mapped_column(String(600))
    target_lang: Mapped[str] = mapped_column(String(15))
    models_json: Mapped[str] = mapped_column(Text)  # in the order of the letters
    winner: Mapped[str | None] = mapped_column(String(200))
    same: Mapped[bool] = mapped_column(Boolean, default=False)  # nobody could tell: the winner is the cheapest
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(100), unique=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    email: Mapped[str | None] = mapped_column(String(254))
    waiting: Mapped[bool] = mapped_column(Boolean, default=False)  # registered by themselves; a user has to let them in
    totp_enc: Mapped[str | None] = mapped_column(String(300))  # the authenticator app's secret, encrypted; counts once totp_on
    totp_on: Mapped[bool] = mapped_column(Boolean, default=False)
    totp_last: Mapped[int] = mapped_column(Integer, default=0)  # the last code that was used, so it can't be used again
    recovery_json: Mapped[str | None] = mapped_column(Text)  # hashes of the recovery codes that are left
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
