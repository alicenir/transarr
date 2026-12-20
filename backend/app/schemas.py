"""Pydantic API schemas. Secrets are write-only: responses carry has_api_key / api_key_masked."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Vendor = Literal["openai", "anthropic", "gemini", "openai_compat"]
ProviderRole = Literal["primary", "fallback", "polish"]
ArrKind = Literal["radarr", "sonarr", "bazarr"]
OutputProfile = Literal["clean_utf8", "rtl_marks", "ass_rtl"]
SdhMode = Literal["translate", "strip_tags", "skip"]
Gender = Literal["m", "f", "plural", "neutral"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- providers
class ProviderBase(BaseModel):
    name: str
    vendor: Vendor
    base_url: str | None = None
    model_name: str
    role: ProviderRole = "primary"
    max_concurrency: int = Field(2, ge=1, le=64)
    rpm_limit: int = Field(60, ge=1, le=100000)
    cost_per_1m_in: float = Field(0.0, ge=0)
    cost_per_1m_out: float = Field(0.0, ge=0)
    is_active: bool = True


class ProviderCreate(ProviderBase):
    api_key: str | None = None


class ProviderUpdate(BaseModel):
    name: str | None = None
    vendor: Vendor | None = None
    base_url: str | None = None
    model_name: str | None = None
    role: ProviderRole | None = None
    max_concurrency: int | None = Field(None, ge=1, le=64)
    rpm_limit: int | None = Field(None, ge=1, le=100000)
    cost_per_1m_in: float | None = None
    cost_per_1m_out: float | None = None
    is_active: bool | None = None
    api_key: str | None = None  # empty string clears; None keeps


class ProviderOut(ProviderBase, ORM):
    id: int
    has_api_key: bool = False
    api_key_masked: str | None = None
    created_at: datetime


class TestResult(BaseModel):
    ok: bool
    message: str
    latency_ms: int | None = None
    sample: str | None = None


# ---------------------------------------------------------------- glossaries
class GlossaryTermIn(BaseModel):
    source_term: str
    hebrew_term: str
    gender: Gender | None = None
    case_sensitive: bool = False
    notes: str | None = None


class GlossaryTermOut(GlossaryTermIn, ORM):
    id: int


class GlossaryIn(BaseModel):
    external_id: str | None = None
    media_type: Literal["movie", "series"] = "movie"
    title: str
    tone_notes: str | None = None
    terms: list[GlossaryTermIn] = []

    @field_validator("external_id")
    @classmethod
    def _norm_ext(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        v = v.strip().lower()
        if ":" not in v:
            raise ValueError("external_id must look like tmdb:12345 or tvdb:67890")
        return v


class GlossaryOut(ORM):
    id: int
    external_id: str | None
    media_type: str
    title: str
    tone_notes: str | None
    updated_at: datetime
    terms: list[GlossaryTermOut] = []


# ---------------------------------------------------------------- arr
class ArrBase(BaseModel):
    name: str
    kind: ArrKind
    base_url: str
    path_from: str | None = None
    path_to: str | None = None
    enabled: bool = True
    sync_interval_minutes: int = Field(360, ge=5, le=10080)
    respect_monitored: bool = True
    require_bazarr_wanted: bool = False
    allow_embedded_he: bool = False


class ArrCreate(ArrBase):
    api_key: str | None = None


class ArrUpdate(BaseModel):
    name: str | None = None
    base_url: str | None = None
    path_from: str | None = None
    path_to: str | None = None
    enabled: bool | None = None
    sync_interval_minutes: int | None = Field(None, ge=5, le=10080)
    respect_monitored: bool | None = None
    require_bazarr_wanted: bool | None = None
    allow_embedded_he: bool | None = None
    api_key: str | None = None


class ArrOut(ArrBase, ORM):
    id: int
    has_api_key: bool = False
    api_key_masked: str | None = None
    last_synced_at: datetime | None = None
    last_error: str | None = None


class EligibilityOut(ORM):
    id: int
    arr_instance_id: int
    media_type: str
    external_id: str | None
    arr_item_id: int
    title: str
    file_path: str | None
    target_he_path: str | None
    source_sub_path: str | None
    audio_langs_json: str | None
    embedded_he_subs: bool
    bazarr_missing_he: bool
    decision: str
    reason_code: str
    force_override: bool
    evaluated_at: datetime
    job_id: int | None


class EligibilityOverride(BaseModel):
    force_override: bool


class SyncRunOut(ORM):
    id: int
    trigger: str
    dry_run: bool
    started_at: datetime
    finished_at: datetime | None
    items_checked: int
    queued_count: int
    skipped_count: int
    error_count: int
    summary_json: str | None


# ---------------------------------------------------------------- jobs
class TranslateRequest(BaseModel):
    file_path: str
    output_profile: OutputProfile | None = None
    glossary_id: int | None = None
    sdh_mode: SdhMode | None = None
    output_path: str | None = None
    force: bool = False


class JobOut(ORM):
    id: int
    file_path: str
    output_path: str
    output_profile: str
    glossary_id: int | None
    detected_primary_lang: str | None
    detected_secondary_langs_json: str | None
    status: str
    provider_id: int | None
    tokens_in: int
    tokens_out: int
    estimated_cost_usd: float
    duration_ms: int | None
    total_cues: int
    translated_cues: int
    flagged_cues: int
    error_message: str | None
    created_at: datetime
    completed_at: datetime | None


class CueOut(ORM):
    id: int
    cue_index: int
    start_ms: int
    end_ms: int
    source_text: str
    translated_text: str | None
    detected_lang: str | None
    is_secondary_lang: bool
    is_sdh: bool
    cache_hit: bool
    status: str
    flag_reason: str | None
    retry_count: int


class CuePatch(BaseModel):
    translated_text: str


class HealthOut(BaseModel):
    status: str
    version: str
    db: str
    journal_mode: str
    ffprobe: bool
    workers: int
    queue_depth: int
