# IvritSub — CLAUDE.md

Single-container, self-hosted Hebrew (RTL) subtitle translation service. Replaces Lingarr.
Multilingual / mixed-language source detection, pluggable LLM routing, Fernet-encrypted secrets,
SQLite WAL persistence, Radarr/Sonarr/Bazarr eligibility gating + webhooks.

## Runtime
- Backend: Python 3.12+, FastAPI, SQLAlchemy 2.0 async (aiosqlite), SQLite WAL
  (`PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;` on every connection).
- Subtitles: pysubs2 (SRT, ASS/SSA, VTT) — preserve timing, cue order, inline tags (`<i> <b> <u> ♪`).
- Language detection: lingua-language-detector (offline, per file + per cue).
- Media probing: ffprobe (ffmpeg in runtime image), cached per file keyed by (mtime, size) with TTL.
- Frontend: React + Vite + TypeScript + Tailwind, built to static assets, served by FastAPI on **8787**.
- Theme: true AMOLED (`#000000` bg, `#0a0a0a` / `#141414` surfaces), borderless, `dir="rtl"` Hebrew
  previews, 60–70px touch targets.
- Security: provider + *arr API keys Fernet-encrypted at rest. Key = `IVRISUB_SECRET_KEY` env, else
  auto-generated and persisted at `/config/.secret_key`. Secrets are redacted in logs and API responses
  (responses expose only `has_api_key` / masked tail).

## Layout
```
CLAUDE.md Dockerfile docker-compose.yml .env.example
backend/pyproject.toml
backend/app/{main,config,db,models,schemas}.py
backend/app/connectors/{base,radarr,sonarr,bazarr,probe}.py
backend/app/services/{eligibility,parser,lang_detect,rtl_formatter,validator,router,worker,glossary,watcher,scheduler}.py
backend/app/api/routes_{arr,jobs,providers,glossaries,webhooks}.py
backend/tests/{test_parser_rtl,test_lang_detect,test_validator_retry,test_eligibility}.py + fixtures/
frontend/{package.json,vite.config.ts,index.html}
frontend/src/{App.tsx,api/client.ts,components/*,pages/*}
```

## Database (SQLite WAL, FKs on, cascade where noted, indexed)
providers, glossaries, glossary_terms (cascade), arr_instances, media_eligibility, sync_runs, jobs,
cues (cascade), translation_cache (PK = SHA-256). See `backend/app/models.py` — it is the source of truth.

## Pipeline rules
1. **Parse & SDH**: SDH = `[...]`, `(...)`, `SPEAKER:` prefixes. `sdh_mode`: translate | strip_tags | skip.
2. **Multilingual**: primary_lang = majority lingua result over sampled non-SDH cues. A cue with
   ≥12 alphabetic chars whose lang ≠ primary and ≠ Hebrew → `is_secondary_lang=True` (still translated).
3. **Cache & batching**: key = SHA-256(source_text | detected_lang | model_name | prompt_version |
   glossary_hash). Uncached cues batched 25 (clamped 10–50) with 3 preceding + 2 following read-only
   context cues. Model must return `{"translations":[{"id":1,"text":"..."}]}`.
4. **Validation & surgical retry**: ID parity, non-empty Hebrew when source has words, no
   Latin/CJK/Cyrillic leak (>45% of letters, glossary terms excluded), duration/length sanity.
   Retry ONLY failed IDs: up to 2× primary, then 1× fallback; optional polish pass. Still failing → flagged.
5. **RTL profiles**: `clean_utf8` (optional BOM, wrap ≤42 chars/line, ≤2 lines, no 1-word orphan tail),
   `rtl_marks` (RLM `\u200F` line prefix + LRI/PDI `\u2066…\u2069` around Latin/numbers/codes),
   `ass_rtl` (`.he.ass`, RTL alignment).
6. **Router**: `BaseProviderAdapter` + httpx.AsyncClient, per-provider semaphore, RPM limiter,
   exponential backoff + jitter on 429/5xx. Vendors: openai, anthropic, gemini, openai_compat.
   JSON repair: strip markdown fences, trailing commas, extract outermost object.
7. **Eligibility** (deterministic order, first match wins):
   1. valid `.he.srt`/`.heb.srt` exists → SKIP `ALREADY_EXISTS_HE_SRT`
   2. embedded Hebrew sub & !allow_embedded_he → SKIP `EMBEDDED_HEBREW_PRESENT`
   3. require_bazarr_wanted & not wanted/missing in Bazarr → SKIP `NOT_WANTED_IN_BAZARR`
   4. file missing / unmonitored (when respect_monitored) → SKIP `UNMONITORED_OR_MISSING`
   5. no source subs → SKIP `NO_SOURCE_SUBS`
   6. else TRANSLATE (deduplicated: no second active job for the same output path)
   Language codes normalized: he, heb, iw, he-IL → `he`. Path remap with trailing-slash normalization.
   After writing a subtitle, trigger Bazarr disk scan.

## API
`/api/health`, `/api/providers` (+`/{id}/test`), `/api/glossaries`, `/api/arr` (+`/{id}/test`,
`/sync?dry_run=`), `/api/eligibility`, `/api/jobs` (+`/translate`, `/{id}/retranslate-flagged`,
`PATCH /{id}/cues/{cue_id}`, `/{id}/download`), `/api/webhooks/{radarr,sonarr,bazarr}`.

## Commands
- Backend tests: `cd backend && uv run --python 3.12 --extra dev pytest -q`
- Dev server: `cd backend && uv run uvicorn app.main:app --port 8787 --reload`
- Frontend: `cd frontend && npm install && npm run build` (outputs to `frontend/dist`, copied to `backend/app/static` in Docker)
- Container: `docker compose build && docker compose up -d` → http://localhost:8787

## Conventions
- Never log or return raw API keys; use `app.config.redact()` for any string that might contain one.
- All DB access async; services take an `AsyncSession`. Pure logic (parser, validator, formatter,
  eligibility decision) stays I/O-free so it is unit-testable.
- Tests mock HTTP with `httpx.MockTransport` — no network in tests.
- Env: `TZ=Asia/Jerusalem`, volumes `/config` (DB, secret key) and `/media`.
