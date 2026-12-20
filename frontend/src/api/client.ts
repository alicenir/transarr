export type Vendor = "openai" | "anthropic" | "gemini" | "openai_compat";
export type Role = "primary" | "fallback" | "polish";
export type Profile = "clean_utf8" | "rtl_marks" | "ass_rtl";
export type SdhMode = "translate" | "strip_tags" | "skip";

export interface Provider {
  id: number;
  name: string;
  vendor: Vendor;
  base_url: string | null;
  model_name: string;
  role: Role;
  max_concurrency: number;
  rpm_limit: number;
  cost_per_1m_in: number;
  cost_per_1m_out: number;
  is_active: boolean;
  has_api_key: boolean;
  api_key_masked: string | null;
  created_at: string;
}
export type ProviderInput = Omit<Provider, "id" | "has_api_key" | "api_key_masked" | "created_at"> & { api_key?: string | null };

export interface TestResult { ok: boolean; message: string; latency_ms: number | null; sample: string | null }

export interface Job {
  id: number;
  file_path: string;
  output_path: string;
  output_profile: Profile;
  glossary_id: number | null;
  detected_primary_lang: string | null;
  detected_secondary_langs_json: string | null;
  status: "queued" | "parsing" | "translating" | "validating" | "completed" | "needs_review" | "failed";
  provider_id: number | null;
  tokens_in: number;
  tokens_out: number;
  estimated_cost_usd: number;
  duration_ms: number | null;
  total_cues: number;
  translated_cues: number;
  flagged_cues: number;
  error_message: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface Cue {
  id: number;
  cue_index: number;
  start_ms: number;
  end_ms: number;
  source_text: string;
  translated_text: string | null;
  detected_lang: string | null;
  is_secondary_lang: boolean;
  is_sdh: boolean;
  cache_hit: boolean;
  status: "pending" | "ok" | "retried" | "flagged";
  flag_reason: string | null;
  retry_count: number;
}

export interface ArrInstance {
  id: number;
  name: string;
  kind: "radarr" | "sonarr" | "bazarr";
  base_url: string;
  path_from: string | null;
  path_to: string | null;
  enabled: boolean;
  sync_interval_minutes: number;
  respect_monitored: boolean;
  require_bazarr_wanted: boolean;
  allow_embedded_he: boolean;
  has_api_key: boolean;
  api_key_masked: string | null;
  last_synced_at: string | null;
  last_error: string | null;
}
export type ArrInput = Omit<ArrInstance, "id" | "has_api_key" | "api_key_masked" | "last_synced_at" | "last_error"> & {
  api_key?: string | null;
};

export interface Eligibility {
  id: number;
  arr_instance_id: number;
  media_type: "movie" | "episode";
  external_id: string | null;
  arr_item_id: number;
  title: string;
  file_path: string | null;
  target_he_path: string | null;
  source_sub_path: string | null;
  audio_langs_json: string | null;
  embedded_he_subs: boolean;
  bazarr_missing_he: boolean;
  decision: "translate" | "skip" | "needs_review";
  reason_code: string;
  force_override: boolean;
  evaluated_at: string;
  job_id: number | null;
}

export interface SyncRun {
  id: number;
  trigger: string;
  dry_run: boolean;
  started_at: string;
  finished_at: string | null;
  items_checked: number;
  queued_count: number;
  skipped_count: number;
  error_count: number;
  summary_json: string | null;
}

export interface GlossaryTerm {
  id?: number;
  source_term: string;
  hebrew_term: string;
  gender: "m" | "f" | "plural" | "neutral" | null;
  case_sensitive: boolean;
  notes: string | null;
}
export interface Glossary {
  id: number;
  external_id: string | null;
  media_type: "movie" | "series";
  title: string;
  tone_notes: string | null;
  updated_at: string;
  terms: GlossaryTerm[];
}
export type GlossaryInput = Omit<Glossary, "id" | "updated_at">;

export interface Paged<T> { total: number; counts: Record<string, number>; items: T[] }
export interface Health {
  status: string; version: string; db: string; journal_mode: string; ffprobe: boolean; workers: number; queue_depth: number;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function req<T>(method: string, url: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method, headers: {} };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) {
    init.body = JSON.stringify(body);
    (init.headers as Record<string, string>)["Content-Type"] = "application/json";
  }
  const res = await fetch(url, init);
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j);
    } catch { /* keep statusText */ }
    throw new ApiError(res.status, msg);
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}

const qs = (o: Record<string, string | number | boolean | undefined | null>) => {
  const p = new URLSearchParams();
  Object.entries(o).forEach(([k, v]) => v !== undefined && v !== null && v !== "" && p.set(k, String(v)));
  const s = p.toString();
  return s ? `?${s}` : "";
};

export const api = {
  health: () => req<Health>("GET", "/api/health"),

  providers: () => req<Provider[]>("GET", "/api/providers"),
  createProvider: (b: ProviderInput) => req<Provider>("POST", "/api/providers", b),
  updateProvider: (id: number, b: Partial<ProviderInput>) => req<Provider>("PATCH", `/api/providers/${id}`, b),
  deleteProvider: (id: number) => req<void>("DELETE", `/api/providers/${id}`),
  testProvider: (id: number) => req<TestResult>("POST", `/api/providers/${id}/test`),

  jobs: (p: { status?: string; limit?: number; offset?: number } = {}) => req<Paged<Job>>("GET", `/api/jobs${qs(p)}`),
  job: (id: number) => req<Job>("GET", `/api/jobs/${id}`),
  translate: (b: { file_path: string; output_profile?: Profile; glossary_id?: number | null; sdh_mode?: SdhMode; force?: boolean }) =>
    req<Job>("POST", "/api/jobs/translate", b),
  upload: (f: File, opts: { output_profile?: Profile; glossary_id?: number | null; sdh_mode?: SdhMode }) => {
    const fd = new FormData();
    fd.append("file", f);
    if (opts.output_profile) fd.append("output_profile", opts.output_profile);
    if (opts.glossary_id) fd.append("glossary_id", String(opts.glossary_id));
    if (opts.sdh_mode) fd.append("sdh_mode", opts.sdh_mode);
    return req<Job>("POST", "/api/jobs/upload", fd);
  },
  cues: (id: number, status?: string) => req<Cue[]>("GET", `/api/jobs/${id}/cues${qs({ status })}`),
  patchCue: (jid: number, cid: number, translated_text: string) =>
    req<Cue>("PATCH", `/api/jobs/${jid}/cues/${cid}`, { translated_text }),
  retranslateFlagged: (id: number) => req<Job>("POST", `/api/jobs/${id}/retranslate-flagged`),
  retryJob: (id: number) => req<Job>("POST", `/api/jobs/${id}/retry`),
  deleteJob: (id: number) => req<void>("DELETE", `/api/jobs/${id}`),
  downloadUrl: (id: number) => `/api/jobs/${id}/download`,

  arr: () => req<ArrInstance[]>("GET", "/api/arr"),
  createArr: (b: ArrInput) => req<ArrInstance>("POST", "/api/arr", b),
  updateArr: (id: number, b: Partial<ArrInput>) => req<ArrInstance>("PATCH", `/api/arr/${id}`, b),
  deleteArr: (id: number) => req<void>("DELETE", `/api/arr/${id}`),
  testArr: (id: number) => req<TestResult>("POST", `/api/arr/${id}/test`),
  syncArr: (id: number, dry_run: boolean) => req<SyncRun>("POST", `/api/arr/${id}/sync${qs({ dry_run })}`),
  syncRuns: () => req<SyncRun[]>("GET", "/api/arr/sync-runs"),

  eligibility: (p: { decision?: string; reason?: string; instance_id?: number; q?: string; limit?: number; offset?: number }) =>
    req<Paged<Eligibility>>("GET", `/api/eligibility${qs(p)}`),
  overrideEligibility: (id: number, force_override: boolean) =>
    req<Eligibility>("PATCH", `/api/eligibility/${id}`, { force_override }),
  queueEligibility: (id: number) => req<Eligibility>("POST", `/api/eligibility/${id}/queue`),

  glossaries: () => req<Glossary[]>("GET", "/api/glossaries"),
  createGlossary: (b: GlossaryInput) => req<Glossary>("POST", "/api/glossaries", b),
  replaceGlossary: (id: number, b: GlossaryInput) => req<Glossary>("PUT", `/api/glossaries/${id}`, b),
  deleteGlossary: (id: number) => req<void>("DELETE", `/api/glossaries/${id}`),
};

export const fmtMs = (ms: number) => {
  const s = Math.floor(ms / 1000);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return `${h > 0 ? `${h}:` : ""}${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}.${String(ms % 1000).padStart(3, "0").slice(0, 1)}`;
};
export const basename = (p: string) => p.split(/[\\/]/).pop() ?? p;
export const ago = (iso: string | null) => {
  if (!iso) return "never";
  const t = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : iso + "Z").getTime();
  const d = Math.max(0, (Date.now() - t) / 1000);
  if (d < 60) return `${Math.floor(d)}s ago`;
  if (d < 3600) return `${Math.floor(d / 60)}m ago`;
  if (d < 86400) return `${Math.floor(d / 3600)}h ago`;
  return `${Math.floor(d / 86400)}d ago`;
};
