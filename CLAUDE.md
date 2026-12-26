# TransArr — CLAUDE.md

Single-container, self-hosted subtitle translator for Radarr/Sonarr libraries. Library first: movies
and shows with the subtitles they have, one-click translation, optional automation. Any target
language; Hebrew is the default and right-to-left output gets special care. The UI is English only.
Why it works this way: `docs/DESIGN.md`. User-facing overview: `README.md`.

The app is called **TransArr**, also in everything hidden: the GitHub repository and image, the container, `TRANSARR_`
variables, `transarr.db`, backup file names. From 3.5.0 to 3.10.4 it was called TransAI, a name that another company
uses; don't use it again. Subtitles and test clips from that time still carry it.

## Runtime
- Backend: Python 3.12+, FastAPI, SQLAlchemy 2.0 async (aiosqlite), SQLite WAL with foreign keys on
  for every connection. Tables are created at startup; `backend/app/models.py` is the source of truth.
- Subtitles: pysubs2 (SRT, ASS/SSA, VTT); keep timing, cue order and inline tags.
- Language detection: lingua, offline, per file and per line. Embedded tracks: ffprobe/ffmpeg.
- Frontend: React 19 + Vite + TypeScript + Tailwind 4, no router/state/chart libraries. Built to static
  files and served by FastAPI on **8787**.
- Theme: true black `#000`, cards `#0f0f11` with a faint inset edge, controls `#1c1c20`, one accent `#7aa9ff`,
  white for the main action, Rubik, 48px+ touch targets, `dir` set from the language of each line. Colours,
  the type scale (15/16/18/20/24) and the three corners (chip 10, control 14, card 24) are tokens in
  `index.css`; don't add one-off values.

## Layout
```
backend/app/{main,config,db,models,schemas,settings_store,languages}.py, unlock.py (switches the second step off, run in the container)
backend/app/connectors/  radarr, sonarr, bazarr, mediaserver (Plex, Jellyfin, Emby), probe (ffprobe), tmdb (posters)
backend/app/services/    library (sync + path mapping), selection (what's missing, best source),
                         automation (scheduled runs), bulk (estimate + batches), tasks (cron),
                         translator (queue + workers), router (AI services), story (context),
                         validator, parser, rtl_formatter, screens (player test), frames (stills), sync (timing against the sound), align (exact times from the track inside the video), retime (the Correct the timing button),
                         files (what we wrote, leftovers), journal (the log people read),
                         lang_detect, glossary, auth, twofactor (codes for the second step, pure), qr (its QR code, pure), forgot (temporary passwords), mail (SMTP), events (WebSocket bus), notify (Telegram, Discord),
                         stats (the Stats page; StatDaily and StatTally outlive cleared history),
                         budget (monthly limit), backup, upgrade (video replaced), arrivals (a person's
                         subtitle turns up), learn (terms from edits), compare (services side by side),
                         advice (which model to use and why), blind (the test without names),
                         watching (Plex/Jellyfin/Emby/Overseerr first), listen (subtitles from the sound),
                         watchnow (beta: what is on in Plex/Jellyfin/Emby, first part first, loading it on the player), ahead (its order),
                         undo (30 days of replaced and deleted files), checkup (nightly look at the files
                         already there), updates (is there a new version, and installing it through Portainer's webhook),
                         notes (release notes from CHANGELOG.md),
                         folders (media folders: a library without Radarr or Sonarr), naming (what a file name says,
                         pure), artwork (posters and titles for them)
backend/app/api/         routes_{system,settings,services,models,library,requests,queue,story,screens,log,
                         glossary,webhooks,notify,backup,watch,folders}.py
backend/tests/           pytest, no network (httpx.MockTransport)
frontend/src/            App.tsx, lib/, components/, pages/ (Start.tsx: the quick start, also at /start), settings/
```

## Configuration
- Env (prefix `TRANSARR_`, see `config.py`): only what must exist before the app starts, such as
  `TRANSARR_SECRET_KEY`, `TRANSARR_WORKER_CONCURRENCY`, `TRANSARR_LOG_LEVEL`. Everything else is a
  database setting edited in the UI (`settings_store.py`).
- `/config` holds `transarr.db` and `.secret_key`; `/media` is the library.
- `docs/USER-GUIDE.md` is also the Guide page in the app (`frontend/src/lib/guide.ts` reads it at build time). Update it
  with every change people can see; topics are placed in the menu by `GROUPS` in `pages/Guide.tsx`.
- `docker-compose.override.yml` and `.env` are machine-specific and gitignored. Never print `.env`.

## Rules that must hold
1. **Secrets**: service, *arr and Bazarr keys are Fernet-encrypted at rest. API responses expose only
   whether a key is set. Use `app.config.redact()` for any text that might contain one; logs and the log
   viewer go through it.
2. **Never overwrite silently**: automation skips existing files; replacing one takes a user action.
3. **Pipeline**: parse → detect languages → cache lookup → batches with read-only context → validate →
   retry only the failed lines → fallback services → flag what still fails. A line that stays in the
   source language is flagged, never passed off as translated.
4. **Cache key** = SHA-256 of source text, source and target language, model, `PROMPT_VERSION`, glossary
   hash, story hash and the neighbouring lines. Bump `PROMPT_VERSION` in `router.py` when the prompt changes.
5. **Restart safety**: on shutdown a running request stays `in_progress` and resumes; finished lines are
   kept. Only a user cancel marks it cancelled (`translator.py`, `_stopping`).
6. **Automation** is off by default, waits a per-title delay so Bazarr can find a human-made subtitle,
   respects a per-run cap, and rotates through the library with a saved cursor.
7. **Auth** is optional. When on, every API route and the WebSocket need a session or `X-Api-Key`.
   Webhooks follow the same rule; the URLs shown in Settings carry the key.
8. **Deleting**: only files TransArr wrote, unchanged, inside the library, whose video is gone
   (`files.py`). The one exception: a person may delete a title's translation, whoever made it, from the title's
   page after confirming; never a subtitle in a source language. A sync that would drop many titles at once holds them and asks.
   Every replace, delete and fix of an existing file goes through `undo.keep` first.
   Installing a new version goes through `updates.Updater` only: a person presses it or switched it on, a backup
   comes first, and what was asked for is checked at the next start.
9. **Money**: a batch stops at its spending limit and pauses when a service refuses; choosing a context
   level for one batch never changes the setting that automation uses.
10. Pure logic (parser, validator, formatter, selection) does no I/O, so it stays unit-testable.
11. **Every extra has a switch** (see docs/USER-GUIDE.md section 18). New ones are off by default unless they
    cost nothing and change no file. Half-price batch jobs park a request with `wait_until` and free the
    worker; a job that is out is saved in `options_json` and survives a restart. A request whose source ends
    in `::sound` is written down first (`listen.py`); the transcript is kept in `/config/transcripts`.
12. **A failed request says what kind of failure it is** (`failure()` in `translator.py`); each kind has its named
    buttons in `components/FailActions.tsx`. A model picked for one title lives in `options_json["pick"]`.

13. **Media folders** (`folders.py`): titles from a folder have a negative `radarr_id`/`sonarr_id` and `from_folder`; a
    Radarr or Sonarr sync only looks at positive ones, and adopts a folder title when it's the same file. An unclear name
    is listed for the person, never guessed. Videos are never moved, renamed or deleted. TransArr never mounts a share or
    asks for its password; it writes the compose text (`frontend/src/lib/share.ts`). TMDB gets a title and a year, nothing
    else, and its logo and notice stay on the About card.

## UI conventions
- Plain wording, sentence case, no jargon in errors; say what to do next.
- Page titles state the truth ("26 titles on the way"); never "everything is done" when it isn't.
- Every card and page in Settings has an info button (`Card` requires `help`, texts in `settings/help.ts`): what it
  does, how to use it. Update the text when the card changes.
- Settings save on change. Destructive actions use the in-app dialog (`useUi().ask`), never `confirm()`.
- Live updates arrive over `/api/ws` (`lib/live.tsx`); don't poll.

## Commands
- Backend tests: `cd backend && uv run --python 3.12 --extra dev pytest -q`
- Dev server: `cd backend && uv run uvicorn app.main:app --port 8787 --reload`
- Frontend: `cd frontend && npm install && npm run dev` (proxies `/api` to :8787, override with
  `TRANSARR_API`); `npm run build` type-checks and builds.
- Container: `docker compose up -d --build` → http://localhost:8787
- `.github/workflows/image.yml` runs the tests on every push; a push to `main` publishes
  `ghcr.io/alicenir/transarr` (`latest` and the version). Raise the version with every release: the last number for
  every normal update, new features too (3.10.0, 3.10.1, 3.10.2); a whole number (4.0.0) only for a major change. Write its
  notes in `CHANGELOG.md` (plain words, for the user): the app shows them, and GitHub makes the release page from them.
