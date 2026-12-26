import { useCallback, useEffect, useRef, useState } from "react";

// ---------------------------------------------------------------- types
export type ReqStatus = "pending" | "in_progress" | "completed" | "needs_review" | "failed" | "cancelled";
export interface Sub {
  id: number; kind: "sidecar" | "embedded" | "image"; path: string; lang: string | null; lang_name: string;
  caption: "none" | "sdh" | "forced"; fmt: string | null; title: string | null; created_by_us: boolean; valid: boolean; rtl: boolean;
}
export interface TargetState {
  state: "have" | "invalid" | "forced_only" | "missing";
  in_video: boolean; // the video has this language built in
  request: { id: number; status: ReqStatus; progress: number; flagged: number } | null;
}
export interface MediaItem {
  id: number; title: string | null; include: boolean; monitored: boolean; file_missing: boolean; added_at: string | null;
  subtitles: Sub[]; targets: Record<string, TargetState>; source: Sub | null; file_path?: string | null;
}
export interface Movie extends MediaItem {
  title: string; year: number | null; poster_url: string | null; delay_hours: number | null; from_folder: boolean;
  remote_path?: string | null; requests?: Req[];
}
export interface Episode extends MediaItem { season_number: number; episode_number: number; air_date: string | null }
export interface Season { id: number; number: number; monitored: boolean; include: boolean; missing: number; episodes: Episode[] }
export interface Show {
  id: number; title: string; year: number | null; poster_url: string | null; monitored: boolean; include: boolean;
  from_folder: boolean; delay_hours: number | null; episodes: number; missing: number; translating: number; needs_review: number;
  no_source: number; file_missing: number; seasons: number;
}
export type ShowDetail = Omit<Show, "seasons"> & { seasons: Season[] };
export interface Page<T> { total: number; page: number; size: number; items: T[] }
export type FailKind = "off" | "cut" | "language" | "no_service" | "service" | "source" | "halfway" | "other";
export interface OtherSource { path: string; lang: string | null; lang_name: string; caption: string; kind: "sidecar" | "embedded"; title: string | null }
export type PickLabel = "quality" | "value" | "cheapest";
export interface ModelChoice {
  service_id: number; service: string; model: string; usual: boolean; cost_usd: number | null;
  name?: string; labels?: PickLabel[]; why?: string; seen?: "tested" | "used" | "new"; // only on the recommended ones
  same_show?: number; // so many other episodes of this show were translated with it
}
export interface Advice {
  picks: (ModelChoice & { name: string })[]; models: (ModelChoice & { name: string; test_usd: number | null })[]; test_lines: number;
  tests: { id: number; title: string; winner: string; same: boolean; models: string[]; at: string }[];
}
export interface Req {
  problem?: FailKind | null; // only when it failed
  id: number; title: string; media_type: string; movie_id: number | null; episode_id: number | null;
  source_lang: string | null; target_lang: string; status: ReqStatus; progress: number; done_lines: number;
  total_lines: number; flagged_lines: number; error: string | null; trigger: string; cost_usd: number;
  created_at: string | null; completed_at: string | null; context_level: Level; batch_id: number | null;
  waiting_until?: string | null; // a half-price batch job is out
  watch?: { from: number; until?: number } | null; // Watch now: ready from here to there, in milliseconds
  phase?: string | null;
  from_sound?: boolean; // the source is the video's sound, written down first
}
export type Level = "quick" | "scene" | "full";
export interface Line {
  id: number; position: number; start_ms: number; end_ms: number; source: string; target: string | null;
  status: "pending" | "ok" | "retried" | "flagged" | "passthrough" | "edited"; flag_reason: string | null;
  warnings: string | null; detected_lang: string | null; is_secondary: boolean; service_name: string | null; cache_hit: boolean;
  speaker: string | null; addressee: string | null; check: boolean;
}
export interface Timing { state: "ok" | "off" | "cut" | "unknown" | null; text: string; moved: boolean }
export interface ReqDetail extends Req {
  phase: string | null; timing: Timing | null;
  source_path: string; output_path: string; detected_lang: string | null; secondary_langs: string[]; tokens_in: number;
  tokens_out: number; rtl: boolean; output_exists: boolean; lines: Line[];
}
export interface Service {
  id: number; provider: string; name: string; position: number; enabled: boolean; model: string; base_url: string | null;
  has_api_key: boolean; api_key_masked: string | null; max_concurrency: number; rpm_limit: number;
  cost_per_1m_in: number; cost_per_1m_out: number;
}
export interface Provider { id: string; name: string; needs_key: boolean; needs_base_url?: boolean; default_model: string; models: string[]; prices: Record<string, { in: number; out: number }>; note: string; key_url?: string }
export interface Secret { set: boolean; masked: string | null }
export interface Settings {
  radarr_url: string; radarr_api_key: Secret; plex_url: string; plex_api_key: Secret; jellyfin_url: string; jellyfin_api_key: Secret; emby_url: string; emby_api_key: Secret; overseerr_url: string; overseerr_api_key: Secret; sonarr_url: string; sonarr_api_key: Secret; bazarr_url: string; bazarr_api_key: Secret;
  radarr_default_include: boolean; sonarr_default_include: boolean; skip_unmonitored: boolean;
  source_languages: string[]; target_languages: string[]; first_target_only: boolean;
  output_format: string; rtl_mode: RtlMode; write_bom: boolean; max_line_chars: number; max_lines: number; subtitle_tag: string; add_credit: boolean; check_timing: boolean; match_track: boolean;
  sdh_mode: string; prefer_non_sdh_source: boolean; use_embedded_subtitles: boolean; count_embedded_targets: boolean;
  folders_schedule: string; folders_held: string[]; tmdb_api_key: Secret;
  movies_schedule: string; shows_schedule: string; leftovers_mode: "ask" | "delete"; movies_held: string[]; shows_held: string[];
  context_level: Level; automation_enabled: boolean; automation_schedule: string; max_translations_per_run: number;
  movie_delay_hours: number; show_delay_hours: number;
  batch_size: number; context_before: number; context_after: number; primary_retries: number; fallback_retries: number;
  proofread_enabled: boolean; leak_threshold: number; custom_instructions: string;
  auth_enabled: boolean; login_pictures: boolean; api_key: Secret; onboarding_done: boolean;
  reset_by_message: boolean; register_open: boolean; mail_host: string; mail_port: number; mail_security: "tls" | "starttls" | "none";
  mail_username: string; mail_password: Secret; mail_from: string; notify_telegram_token: Secret; notify_telegram_chat: string; notify_discord_webhook: Secret; notify_done: boolean;
  notify_batch_titles: boolean; notify_failed: boolean; notify_problems: boolean; notify_batches: boolean;
  notify_sample_line: boolean; public_url: string;
  ui_theme: Theme;
  batch_api: "off" | "automatic" | "everything";
  listen_mode: "off" | "ask" | "auto"; listen_url: string; listen_api_key: Secret; listen_model: string; listen_price: number;
  next_enabled: boolean; next_plex: boolean; next_jellyfin: boolean; next_emby: boolean; next_requests: boolean; next_episodes_ahead: number; next_request_days: number;
  watch_mode: "off" | "ask" | "auto"; watch_minutes: number; watch_per_day: number; watch_at_once: number; watch_reload: boolean; watch_stop: boolean; watch_next: boolean; watch_next_count: number; notify_watch: boolean; notify_watch_limit: boolean;
  recommend_enabled: boolean; compare_enabled: boolean; learn_enabled: boolean; learn_min_count: number;
  human_arrival: "off" | "ask" | "human"; upgrade_check: "off" | "check" | "fix"; forced_enabled: boolean; dual_enabled: boolean; dual_original_on_top: boolean;
  update_check: boolean; update_hook: Secret; update_auto: boolean;
  undo_enabled: boolean; undo_days: number;
  checkup_enabled: boolean; checkup_marks: boolean; checkup_timing: boolean;
  backup_enabled: boolean; backup_schedule: string; backup_keep: number;
  budget_enabled: boolean; budget_usd: number; budget_warn_pct: number; budget_stops: "automatic" | "everything"; notify_budget: boolean;
}
export type Theme = "dim" | "dark" | "black";
export interface Mapping { id: number; remote_prefix: string; local_prefix: string }
export interface Detected {
  proposals: { remote_prefix: string; local_prefix: string; matched: number; sources: string[]; identity: boolean }[];
  unmatched: { source: string; remote_path: string }[]; sampled: number; errors: string[];
}
export interface Lang { code: string; name: string; rtl: boolean }
export interface Task {
  name: string; title: string; schedule: string | null; schedule_key: string | null; enabled: boolean; running: boolean; next_run_at: string | null;
  last_run_at: string | null; last_status: string | null; last_message: string | null;
}
export interface Term {
  id: number; source_term: string; target_term: string; target_lang: string | null; show_id: number | null; movie_id: number | null;
  scope: string; scope_title: string | null; notes: string | null; case_sensitive: boolean;
}
export interface LogEntry {
  id: number; time: string; level: string; source: string; title: string; hint: string | null; detail: string | null;
  failure: boolean; resolved: boolean; action: "retry" | "services" | "connections" | "task" | "rescan" | "system" | "check" | "title" | null; action_ref: string | null;
}
export interface Leftover { key: string; title: string; kind: string; reason: "deleted" | "replaced"; removed_at: string | null; files: string[] }
export interface KeptFile {
  id: number; title: string; file: string; path: string; action: "replaced" | "changed" | "deleted"; lang: string; by_us: boolean;
  kept_at: string; movie_id: number | null; episode_id: number | null;
}
export interface KeptList { enabled: boolean; days: number; files: KeptFile[] }
export interface CheckedFile {
  path: string; title: string; file: string; lang: string; problem: "backwards" | "unmarked" | "off" | "cut"; text: string; fixable: boolean; by_us: boolean;
  movie_id: number | null; episode_id: number | null; show_id: number | null;
}
export interface CheckupList { enabled: boolean; checked: number; timing: boolean; waiting: number; files: CheckedFile[] }
export type RtlMode = "strong" | "standard" | "plain" | "flipped";

// ---------------------------------------------------------------- media folders
export type FolderKind = "movies" | "shows" | "mixed";
export interface UnknownFile { path: string; name: string; needs: "show" | "episode" | "movie" | "kind"; why: string }
export interface MediaFolder {
  id: number; path: string; kind: FolderKind; looked_at: string | null; movies: number; shows: number; episodes: number;
  unknown: UnknownFile[]; unknown_count: number; waiting: number; left_out: number; elsewhere: number; error: string | null;
}
export interface FolderList { folders: MediaFolder[]; looking: boolean }
export interface FolderPreview {
  path: string; kind: FolderKind; files: number; elsewhere: number; can_write: boolean;
  movies: { title: string; year: number | null; name: string }[]; movie_count: number;
  shows: { title: string; year: number | null; seasons: number; episodes: number }[]; show_count: number; episode_count: number;
  unknown: UnknownFile[]; unknown_count: number;
}
export interface TmdbHit { tmdb_id: number; title: string; year: number | null; poster_url: string | null }

// ---------------------------------------------------------------- library wall
export type WallState = "busy" | "need" | "check" | "wrong" | "none" | "lost" | "ready" | "off";
export interface WallItem {
  kind: "movie" | "show"; id: number; title: string; year: number | null; poster_url: string | null; include: boolean;
  added_at: string | null; state: WallState; counts: Partial<Record<WallState, number>>; total: number; progress: number | null;
  check_lines: number; check_id: number | null;
}
export interface Wall { items: WallItem[]; need: { movies: number; episodes: number }; total: number; connected: boolean; syncing: boolean }

// ---------------------------------------------------------------- bulk and queue
export interface ScopeBody { movies?: number[]; shows?: number[]; seasons?: number[]; episodes?: number[]; all_missing?: boolean; exclude?: string[] }
export interface Price { cost_usd: number | null; from_real_costs: boolean; seconds: number; services: { name: string; model: string }[] }
export interface Estimate {
  titles: number; lines: number; levels: Record<Level, Price>; skipped: Record<string, number>;
  groups: { key: string; name: string; kind: "movies" | "show"; count: number; lines: number; items: { title: string; lines: number }[] }[];
}
export interface Batch {
  id: number; title: string; status: "running" | "paused" | "completed" | "cancelled"; paused_reason: "user" | "cap" | "service" | "trial" | null;
  context_level: Level; cap_usd: number | null; spent_usd: number; trial: boolean; total: number; done: number; failed: number;
}
export type QueueItem = Req & { poster_url: string | null; show_id: number | null; phase: string | null; running: boolean };
export interface Queue {
  paused: boolean; batches: Batch[]; running: QueueItem[]; waiting: QueueItem[]; waiting_total: number; finished: QueueItem[];
  check: { titles: number; lines: number; first_id: number | null }; seconds_left: number;
}

// ---------------------------------------------------------------- story
export type Gender = "f" | "m" | "group" | "unknown";
export interface Character { name: string; aliases: string[]; target_name: string; gender: Gender; note: string; edited: boolean }
export interface Story {
  target_lang: string; summary: string; characters: Character[]; register: "everyday" | "slang" | "formal" | "period"; swearing: "keep" | "soften";
  read_at: string | null; episodes: { episode_id: number; season: number; number: number; title: string | null; summary: string }[];
}
export interface PersonLines { total: number; request_ids: number[]; lines: { source: string; target: string | null; speaker: string | null; addressee: string | null }[] }

// ---------------------------------------------------------------- screens
export type Seen = "perfect" | "jumped" | "boxes" | "boxes_jumped";
export interface Player { id: number; name: string; result: Seen | null }
export interface Advice { mode: RtlMode; problem: "conflict" | "recheck" | null; names: string[] }
export interface Screens {
  mode: RtlMode; players: Player[]; advice: Advice | null; clip: { line: string; marked: string; name: string; folder: string; ready: boolean };
  tricky: { name: string; plain: string[]; ours: string[] }[]; max_line_chars: number; wraps: Record<string, string[]>;
  finished_files: number; rtl_targets: string[];
}
export interface Stats {
  daily: { date: string; files: number; lines: number; cost_usd: number }[];
  totals: { files: number; lines: number; cost_usd: number };
  by_status: Partial<Record<ReqStatus, number>>;
  library: { movies: number; shows: number; episodes: number; movies_missing: number; episodes_missing: number; files_not_found: number };
  recent: Req[];
}
export interface Coverage { total: number; ours: number; theirs: number; missing: number; cant: number }
export interface Dashboard {
  days: number; start: string; unit: "day" | "week" | "month"; target_languages: string[];
  coverage: { movies: Coverage; episodes: Coverage };
  totals: { titles: number; lines: number; characters: number; cost_usd: number };
  previous: { titles: number; lines: number; characters: number; cost_usd: number } | null;
  series: { date: string; titles: number; lines: number; cost_usd: number }[];
  models: { model: string; titles: number; lines: number; flagged: number; seconds: number; cost_usd: number }[];
  triggers: Record<string, number>;
  quality: { titles: number; lines: number; flagged: number; reused: number; timed: number; seconds: number; edited: number };
  to_check: { titles: number; lines: number };
  languages: { lang: string; files: number; ours: number }[];
  recent: { id: number; title: string; kind: string; status: ReqStatus; lines: number; flagged: number; cost_usd: number; model: string | null;
    completed_at: string | null; poster_url: string | null; show_id: number | null; movie_id: number | null }[];
}
export interface Status {
  version: string; update: string | null; whats_new: boolean; updating: string | null; update_problem: string | null; ffprobe: boolean; media_dir: string; media_dir_exists: boolean; radarr: boolean; sonarr: boolean; bazarr: boolean; folders: boolean;
  services: number; active: number; paused: boolean; open_failures: number; target_languages: string[];
  budget: BudgetView | null;
}
export interface ReleaseNotes { version: string; date: string | null; items: { lead: string; text: string }[] }
export interface BackupInfo { name: string; size: number; created: string; kind: "scheduled" | "manual" | "before-restore" | "before-update" | "uploaded" }
export interface BackupList { backups: BackupInfo[]; can_restart: boolean }
export interface RestoreResult { keys_ok: boolean; translations: number; restarting: boolean }
export interface Arrival { id: number; title: string; lang: string; ours: string; theirs: string; overwritten: boolean; found_at: string }
export interface BudgetView { limit: number; spent: number; pct: number; warn_pct: number; stops: "automatic" | "everything"; near: boolean; over: boolean; month: string }
/** What the sign-in page shows behind the form. */
export interface SignInPicture { key: string; title: string; year: number | null; wide: string; tall: string | null; logo: string | null }
export interface Person { id: number; username: string; you: boolean; email: string | null; waiting: boolean; two_factor: boolean; last_login_at: string | null }
export interface AuthState { auth_enabled: boolean; has_users: boolean; user: string | null; can_register: boolean; two_factor: boolean; recovery_left: number; onboarding_done: boolean }

// ---------------------------------------------------------------- fetch
export class ApiError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError("Can't reach TransArr. Check that the container is running.", 0);
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    if (res.status === 401 && !path.startsWith("/auth/")) window.dispatchEvent(new Event("transarr:unauthorised"));
    const d = data?.detail;
    // FastAPI validation errors arrive as a list of {loc, msg}
    const msg = Array.isArray(d) ? d.map((e) => `${e.loc?.at(-1)}: ${e.msg}`).join("; ") : d;
    throw new ApiError(msg || `The server answered with error ${res.status}.`, res.status);
  }
  return data as T;
}
export const api = {
  get: <T,>(p: string) => call<T>("GET", p),
  post: <T,>(p: string, b: unknown = {}) => call<T>("POST", p, b),
  put: <T,>(p: string, b: unknown) => call<T>("PUT", p, b),
  patch: <T,>(p: string, b: unknown) => call<T>("PATCH", p, b),
  del: <T,>(p: string) => call<T>("DELETE", p),
};
export const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Fetch on mount and when `path` changes; keeps old data while reloading, ignores stale answers. */
export function useApi<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(path !== null);
  const seq = useRef(0);
  const reload = useCallback(async () => {
    if (path === null) return;
    const mine = ++seq.current;
    setLoading(true);
    try {
      const d = await api.get<T>(path);
      if (mine === seq.current) { setData(d); setError(null); }
    } catch (e) {
      if (mine === seq.current) setError(errText(e));
    } finally {
      if (mine === seq.current) setLoading(false);
    }
  }, [path]);
  useEffect(() => { void reload(); return () => { seq.current++; }; }, [reload]);
  return { data, error, loading, reload, setData };
}
