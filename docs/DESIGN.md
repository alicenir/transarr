# TransArr — redesign (v2)

Status: **approved and built (v2.0)**. Decisions: any target language with Hebrew as the default; the UI is English only. Replaces the v1 "eligibility table + job queue" design.

## 1. What went wrong in v1

v1 was built around *machinery* (eligibility decisions, sync runs, jobs, glossaries keyed by
`tmdb:` IDs). You had to think like the pipeline to use it. Lingarr gets the shape right:
**your library is the app** — you open Movies or TV Shows, see which subtitles each title has,
and translate from there; automation and settings wrap around that.

v2 keeps Lingarr's shape and v1's engine (which is already stronger than Lingarr's), and fixes
the things Lingarr does badly — above all, Hebrew/RTL.

## 2. Product shape

```
┌ Sidebar ──────────┐
│ Dashboard          │  totals, "missing Hebrew" counts, activity chart, service usage, cost
│ Movies             │  library table, synced from Radarr
│ TV Shows           │  show → season → episode, synced from Sonarr
│ Translations  (3)  │  live queue; badge = active count
│ Settings           │  overview page of cards (not a deep tree)
└────────────────────┘
```

### Movies / TV Shows (the main screen)
- One row per title: poster thumb, title/year, **subtitle badges** (`EN`, `EN·SDH`, `HE ✓`,
  `HE ⟳ 42%`, `HE ⚠ 3 flagged`), include toggle, delay.
- **Click a source badge → "Translate to Hebrew"** (plus other targets if configured, and an
  "Advanced…" sheet: service, output profile, SDH handling). Same gesture as Lingarr.
- **Filters Lingarr lacks:** `Missing target` · `Has source` · `Translating` · `Needs review` ·
  `Excluded` · `No subtitles at all`. Sort by title / added / last translated.
  Possible because v2 **stores subtitles in the DB** (Lingarr rescans disk every view).
- Bulk select → translate / include / exclude, with a toast when the batch is queued and when it
  finishes.
- TV: show row rolls up episode status ("12/24 have HE"); expand → seasons → episodes, all
  pre-computed (no lazy filename-substring matching).
- Clear empty state: "Connect Radarr" → onboarding.

### Translations (queue + history)
- Columns: title (links back to the movie/episode), source → target, service, status, progress,
  flagged count, cost, finished.
- Status filter chips. Statuses: `Pending, InProgress, Completed, NeedsReview, Failed, Cancelled,
  Interrupted`.
- Actions: cancel · **resume** (keeps translated lines) · retry (start over) ·
  re-translate flagged · proofread · delete.
- **Detail page:** live stream of cues as they're translated — source | Hebrew (true RTL), which
  service produced each line (fallback visible), flagged lines highlighted with the reason,
  inline edit, per-line "ask AI again", download.

### Settings — one overview page of cards, auto-save with a "saved" pill
| Card | Contents |
|---|---|
| **Connections** | Radarr, Sonarr (URL + key + Test), optional Bazarr. **Path mapping with auto-detect**: reads each *arr's root folders and proposes the `/media/...` equivalent, verifying a real file exists. Webhook URLs to copy, with step-by-step instructions. |
| **Translation services** | Ordered list: Primary, Fallback 1..n. Multiple instances per provider (e.g. two models). Test button shows a real Hebrew sample. Providers: OpenAI, Anthropic, Gemini, DeepSeek, Mistral, xAI, OpenAI-compatible/Ollama, DeepL. |
| **Languages** | Source priority (drag order), target languages (drag order; Hebrew first by default), "only first target" toggle. |
| **Subtitle output** | RTL profile (`rtl_marks` default / `clean_utf8` / `ass_rtl`), file naming (`.he.srt`, optional tag like `.he.transarr.srt`), BOM, max chars/line, SDH handling, extract embedded subtitles. Live preview of a sample cue. |
| **Automation** | Library sync schedule, automatic translation on/off + schedule, max per run, default delay (hours) per movies/shows, include new items by default, exclude unmonitored. |
| **Quality & prompts** (advanced) | Batch size, context lines, retries, proofread pass, glossary (names/terms, global + per-show), prompt editor with placeholders. |
| **Security** | Login on/off, users, API key. |
| **System** | Tasks (sync / automation / cleanup: last run, next run, Run now), live logs, backup/export settings. |

### Onboarding (first run)
1. Create login (or skip on a trusted LAN). 2. Connect Radarr/Sonarr → path mapping verified
against a real file. 3. Add a translation service → test. 4. Pick languages (Hebrew preset).
5. Lands on Movies with the "Missing Hebrew" filter on.

## 3. Engine (keep v1's strengths, adopt Lingarr's model)

**Data model** (SQLite WAL): `movies`, `shows`, `seasons`, `episodes` (arr IDs, path, file
size/mtime, include flag, delay override) · `subtitles` (media FK, path, lang, caption type
forced/sdh, source = sidecar|embedded, is_valid_hebrew) · `translation_requests` ·
`translation_lines` (per cue: source, target, service, status, flag reason, retries) ·
`services` (ordered instances, Fernet-encrypted keys) · `settings` (key/value) · `path_mappings`
· `glossary_terms` · `translation_cache` · `stats_daily` · `users`.

**Sync:** Radarr `/movie`, Sonarr `/series` + `/episodefile` (bulk, no N+1). Prefix-anchored path
mapping. Subtitle scan by filename convention + ffprobe for embedded tracks; stored, refreshed on
sync and on webhook. Change detection by file size+mtime (not just paths).

**Automation:** candidate = included + delay elapsed + has source + target missing + no active
request. Round-robin cursor **persisted** in DB. Webhooks (`Download`, `Upgrade`, `Rename`,
`SeriesAdd`) re-sync that item and apply the *same* rules (Lingarr's webhooks skip include/age).

**Translation (v1 engine, already tested):**
- Batches of 25 cues with read-only context before/after **across batch boundaries**.
- JSON output validated per cue: ID parity, Hebrew present, no Latin/Cyrillic leak, length
  sanity → surgical retry of failed cues only → fallback service → flag (never silently keep
  English, which Lingarr's batch mode does).
- Mixed-language source detection per cue; SDH modes; tag masking (`<i>`, `{\an8}` preserved).
- Cache keyed by text+lang+model+prompt+glossary → re-runs and resumes are free.
- **RTL output** (Lingarr has none): RLM + LRI/PDI isolation, balanced 2-line wrap without
  orphans, cp1255 input detection, optional BOM.
- After writing: tell Bazarr/Sonarr/Radarr to rescan.

**Realtime:** one WebSocket (`/api/ws`) pushes request progress, per-line events, active count,
task state and log lines. Lingarr's SignalR equivalent.

**Concurrency:** separate pools — library sync never blocks translations (Lingarr shares one
worker for everything).

## 4. Fixes vs. Lingarr (summary)
RTL output · cp1255 input · validation + flagging · context across batches · persisted subtitles
→ real filters · media ↔ request links · status filters · toasts for errors · path mapping UI with
auto-detect · prefix-anchored mappings · persisted automation cursor · webhooks respect rules ·
bulk Sonarr sync · settings on one overview page · no native `confirm()` dialogs.

## 5. What happens to v1 code
- **Kept:** parser, lang_detect, rtl_formatter, validator, router (adapters, retry, JSON repair),
  glossary hashing, cache, Fernet config, probe/extraction, PathMapper, Docker setup, tests for
  these.
- **Replaced:** eligibility service/table, sync runs, arr instance model, all frontend pages.
- **New:** media library models + sync, subtitle index, automation job, request/line model with
  resume, WebSocket hub, settings store, auth, onboarding, dashboard.

## 6. Build order (each step tested before the next)
1. Data model + library sync + subtitle index (against mocked Radarr/Sonarr) + path mapping.
2. Translation requests on the v1 engine: per-line persistence, resume/retry, WebSocket progress.
3. Automation + webhooks + tasks.
4. UI: shell, Movies, TV, Translations + detail, Settings overview, onboarding, dashboard.
5. Docker build, run against your real library (dry run first), push to GitHub.
