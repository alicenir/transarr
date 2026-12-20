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


class Provider(Base):
    __tablename__ = "providers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    vendor: Mapped[str] = mapped_column(String(20))  # openai|anthropic|gemini|openai_compat
    base_url: Mapped[str | None] = mapped_column(String(500))
    api_key_enc: Mapped[str | None] = mapped_column(Text)
    model_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(20), default="primary")  # primary|fallback|polish
    max_concurrency: Mapped[int] = mapped_column(Integer, default=2)
    rpm_limit: Mapped[int] = mapped_column(Integer, default=60)
    cost_per_1m_in: Mapped[float] = mapped_column(Float, default=0.0)
    cost_per_1m_out: Mapped[float] = mapped_column(Float, default=0.0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (Index("ix_providers_role_active", "role", "is_active"),)


class Glossary(Base):
    __tablename__ = "glossaries"
    id: Mapped[int] = mapped_column(primary_key=True)
    external_id: Mapped[str | None] = mapped_column(String(100), unique=True, nullable=True)
    media_type: Mapped[str] = mapped_column(String(10), default="movie")  # movie|series
    title: Mapped[str] = mapped_column(String(300))
    tone_notes: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    terms: Mapped[list[GlossaryTerm]] = relationship(
        back_populates="glossary", cascade="all, delete-orphan", passive_deletes=True, lazy="selectin"
    )


class GlossaryTerm(Base):
    __tablename__ = "glossary_terms"
    id: Mapped[int] = mapped_column(primary_key=True)
    glossary_id: Mapped[int] = mapped_column(ForeignKey("glossaries.id", ondelete="CASCADE"), index=True)
    source_term: Mapped[str] = mapped_column(String(300))
    hebrew_term: Mapped[str] = mapped_column(String(300))
    gender: Mapped[str | None] = mapped_column(String(10))  # m|f|plural|neutral|None
    case_sensitive: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str | None] = mapped_column(Text)

    glossary: Mapped[Glossary] = relationship(back_populates="terms")


class ArrInstance(Base):
    __tablename__ = "arr_instances"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(10))  # radarr|sonarr|bazarr
    base_url: Mapped[str] = mapped_column(String(500))
    api_key_enc: Mapped[str | None] = mapped_column(Text)
    path_from: Mapped[str | None] = mapped_column(String(500))
    path_to: Mapped[str | None] = mapped_column(String(500))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    sync_interval_minutes: Mapped[int] = mapped_column(Integer, default=360)
    respect_monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    require_bazarr_wanted: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_embedded_he: Mapped[bool] = mapped_column(Boolean, default=False)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)


class SyncRun(Base):
    __tablename__ = "sync_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    trigger: Mapped[str] = mapped_column(String(10))  # manual|schedule|webhook
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    items_checked: Mapped[int] = mapped_column(Integer, default=0)
    queued_count: Mapped[int] = mapped_column(Integer, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    summary_json: Mapped[str | None] = mapped_column(Text)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    file_path: Mapped[str] = mapped_column(String(1000))
    output_path: Mapped[str] = mapped_column(String(1000))
    output_profile: Mapped[str] = mapped_column(String(20), default="rtl_marks")
    glossary_id: Mapped[int | None] = mapped_column(ForeignKey("glossaries.id", ondelete="SET NULL"))
    detected_primary_lang: Mapped[str | None] = mapped_column(String(10))
    detected_secondary_langs_json: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    provider_id: Mapped[int | None] = mapped_column(ForeignKey("providers.id", ondelete="SET NULL"))
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    total_cues: Mapped[int] = mapped_column(Integer, default=0)
    translated_cues: Mapped[int] = mapped_column(Integer, default=0)
    flagged_cues: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    cues: Mapped[list[Cue]] = relationship(
        back_populates="job", cascade="all, delete-orphan", passive_deletes=True, order_by="Cue.cue_index"
    )

    __table_args__ = (
        Index("ix_jobs_status", "status"),
        Index("ix_jobs_output_path", "output_path"),
        Index("ix_jobs_created_at", "created_at"),
    )


class MediaEligibility(Base):
    __tablename__ = "media_eligibility"
    id: Mapped[int] = mapped_column(primary_key=True)
    arr_instance_id: Mapped[int] = mapped_column(ForeignKey("arr_instances.id", ondelete="CASCADE"))
    media_type: Mapped[str] = mapped_column(String(10))  # movie|episode
    external_id: Mapped[str | None] = mapped_column(String(100))
    arr_item_id: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(500))
    file_path: Mapped[str | None] = mapped_column(String(1000))
    target_he_path: Mapped[str | None] = mapped_column(String(1000))
    source_sub_path: Mapped[str | None] = mapped_column(String(1000))
    audio_langs_json: Mapped[str | None] = mapped_column(Text)
    embedded_he_subs: Mapped[bool] = mapped_column(Boolean, default=False)
    bazarr_missing_he: Mapped[bool] = mapped_column(Boolean, default=False)
    decision: Mapped[str] = mapped_column(String(15))  # translate|skip|needs_review
    reason_code: Mapped[str] = mapped_column(String(40))
    force_override: Mapped[bool] = mapped_column(Boolean, default=False)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))

    __table_args__ = (
        UniqueConstraint("arr_instance_id", "media_type", "arr_item_id", name="uq_elig_item"),
        Index("ix_elig_decision", "decision"),
        Index("ix_elig_file_path", "file_path"),
    )


class Cue(Base):
    __tablename__ = "cues"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    cue_index: Mapped[int] = mapped_column(Integer)
    start_ms: Mapped[int] = mapped_column(Integer)
    end_ms: Mapped[int] = mapped_column(Integer)
    source_text: Mapped[str] = mapped_column(Text)
    translated_text: Mapped[str | None] = mapped_column(Text)
    detected_lang: Mapped[str | None] = mapped_column(String(10))
    is_secondary_lang: Mapped[bool] = mapped_column(Boolean, default=False)
    is_sdh: Mapped[bool] = mapped_column(Boolean, default=False)
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending|ok|retried|flagged
    flag_reason: Mapped[str | None] = mapped_column(Text)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)

    job: Mapped[Job] = relationship(back_populates="cues")

    __table_args__ = (
        Index("ix_cues_job_index", "job_id", "cue_index"),
        Index("ix_cues_job_status", "job_id", "status"),
    )


class TranslationCache(Base):
    __tablename__ = "translation_cache"
    cache_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_lang: Mapped[str | None] = mapped_column(String(10))
    model_name: Mapped[str] = mapped_column(String(200))
    prompt_version: Mapped[str] = mapped_column(String(20))
    glossary_hash: Mapped[str] = mapped_column(String(64))
    translated_text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
