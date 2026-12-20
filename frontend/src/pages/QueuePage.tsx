import { useCallback, useEffect, useRef, useState } from "react";
import { api, ago, basename, type Glossary, type Job, type Profile, type SdhMode } from "../api/client";
import CueDiffDrawer from "../components/CueDiffDrawer";
import { Button, Card, Chip, Empty, Field, Stat, inputCls, usePoll, useToast } from "../components/ui";

const FILTERS = [
  { id: "", label: "All" },
  { id: "queued,parsing,translating,validating", label: "Active" },
  { id: "needs_review", label: "Review" },
  { id: "failed", label: "Failed" },
  { id: "completed", label: "Done" },
];

export default function QueuePage({ openJobId, setOpenJobId }: { openJobId: number | null; setOpenJobId: (id: number | null) => void }) {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [filter, setFilter] = useState("");
  const [open, setOpen] = useState<Job | null>(null);
  const [showNew, setShowNew] = useState(false);
  const toast = useToast();

  const load = useCallback(async () => {
    try {
      const r = await api.jobs({ status: filter || undefined, limit: 100 });
      setJobs(r.items);
      setCounts(r.counts);
    } catch { /* offline: keep last state */ }
  }, [filter]);
  usePoll(load, 3000, [load]);

  useEffect(() => {
    if (openJobId == null) { setOpen(null); return; }
    api.job(openJobId).then(setOpen).catch(() => setOpenJobId(null));
  }, [openJobId, setOpenJobId]);
  useEffect(() => { // keep drawer header fresh while polling
    if (open) { const j = jobs.find((x) => x.id === open.id); if (j && j.status !== open.status) setOpen(j); }
  }, [jobs, open]);

  const active = ["queued", "parsing", "translating", "validating"].reduce((a, s) => a + (counts[s] ?? 0), 0);

  return (
    <div className="flex flex-col gap-6">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <Stat label="Active" value={active} />
        <Stat label="Completed" value={counts.completed ?? 0} tone="ok" />
        <Stat label="Needs review" value={counts.needs_review ?? 0} tone={counts.needs_review ? "warn" : undefined} />
        <Stat label="Failed" value={counts.failed ?? 0} tone={counts.failed ? "bad" : undefined} />
      </div>

      <div className="flex gap-2 items-center flex-wrap">
        <div className="flex gap-2 overflow-x-auto flex-1">
          {FILTERS.map((f) => (
            <button key={f.id} onClick={() => setFilter(f.id)}
              className={`min-h-[56px] px-5 rounded-2xl text-sm whitespace-nowrap ${filter === f.id ? "bg-white text-black font-semibold" : "bg-s1 text-mute hover:text-white"}`}>{f.label}</button>
          ))}
        </div>
        <Button kind="primary" onClick={() => setShowNew((v) => !v)}>{showNew ? "Close" : "+ Translate"}</Button>
      </div>

      {showNew && <NewJob onCreated={(j) => { toast(`Job #${j.id} queued → ${basename(j.output_path)}`); load(); }} />}

      {jobs.length === 0 ? (
        <Empty title="No jobs yet">Add a provider, then translate a file here or connect Radarr/Sonarr on the Library tab.</Empty>
      ) : (
        <div className="flex flex-col gap-2">
          {jobs.map((j) => <JobRow key={j.id} job={j} onOpen={() => setOpenJobId(j.id)} onChanged={load} />)}
        </div>
      )}

      <CueDiffDrawer job={open} onClose={() => setOpenJobId(null)} onChanged={load} />
    </div>
  );
}

function JobRow({ job: j, onOpen, onChanged }: { job: Job; onOpen: () => void; onChanged: () => void }) {
  const toast = useToast();
  const pct = j.total_cues ? Math.round(((j.translated_cues + j.flagged_cues) / j.total_cues) * 100) : 0;
  const running = ["parsing", "translating", "validating"].includes(j.status);
  const secondary: string[] = j.detected_secondary_langs_json ? JSON.parse(j.detected_secondary_langs_json) : [];
  return (
    <div className="bg-s1 rounded-2xl flex items-stretch overflow-hidden">
      <button onClick={onOpen} className="flex-1 min-w-0 text-left px-4 py-3 min-h-[72px] hover:bg-s2 flex flex-col justify-center gap-1.5">
        <div className="flex items-center gap-2 min-w-0">
          <span className="font-medium truncate">{basename(j.output_path)}</span>
          <Chip value={j.status} />
          {j.flagged_cues > 0 && <span className="text-xs text-warn whitespace-nowrap">{j.flagged_cues} flagged</span>}
        </div>
        <div className="flex items-center gap-3 text-xs text-mute">
          <span>#{j.id}</span>
          {j.detected_primary_lang && <span>{j.detected_primary_lang}{secondary.length ? ` + ${secondary.join(",")}` : ""} → he</span>}
          <span>{j.output_profile}</span>
          {j.estimated_cost_usd > 0 && <span>${j.estimated_cost_usd.toFixed(3)}</span>}
          <span className="ml-auto">{ago(j.completed_at ?? j.created_at)}</span>
        </div>
        {(running || (j.total_cues > 0 && j.status !== "completed")) && (
          <div className="h-1 bg-s3 rounded-full overflow-hidden"><div className="h-full bg-accent transition-all" style={{ width: `${pct}%` }} /></div>
        )}
        {j.error_message && <div className="text-xs text-bad truncate">{j.error_message}</div>}
      </button>
      {j.status === "failed" && (
        <button onClick={async () => { await api.retryJob(j.id); toast("Re-queued"); onChanged(); }}
          className="px-5 text-sm text-mute hover:text-white hover:bg-s2 min-w-[72px]">Retry</button>
      )}
      {["completed", "needs_review"].includes(j.status) && (
        <a href={api.downloadUrl(j.id)} className="px-5 text-sm text-mute hover:text-white hover:bg-s2 min-w-[72px] flex items-center justify-center" aria-label="Download">⤓</a>
      )}
    </div>
  );
}

function NewJob({ onCreated }: { onCreated: (j: Job) => void }) {
  const [path, setPath] = useState("");
  const [profile, setProfile] = useState<Profile>("rtl_marks");
  const [sdh, setSdh] = useState<SdhMode>("translate");
  const [gloss, setGloss] = useState<number | null>(null);
  const [glossaries, setGlossaries] = useState<Glossary[]>([]);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const toast = useToast();
  useEffect(() => { api.glossaries().then(setGlossaries).catch(() => {}); }, []);

  const run = async (fn: () => Promise<Job>) => {
    setBusy(true);
    try { onCreated(await fn()); setPath(""); } catch (e) { toast((e as Error).message, "bad"); } finally { setBusy(false); }
  };

  return (
    <Card className="flex flex-col gap-4">
      <div className="grid md:grid-cols-3 gap-3">
        <Field label="Output profile">
          <select className={inputCls} value={profile} onChange={(e) => setProfile(e.target.value as Profile)}>
            <option value="rtl_marks">RTL marks (.he.srt) — best for TVs</option>
            <option value="clean_utf8">Clean UTF-8 (.he.srt)</option>
            <option value="ass_rtl">ASS RTL (.he.ass)</option>
          </select>
        </Field>
        <Field label="SDH (hearing-impaired) cues">
          <select className={inputCls} value={sdh} onChange={(e) => setSdh(e.target.value as SdhMode)}>
            <option value="translate">Translate them</option>
            <option value="strip_tags">Strip [..] (..) SPEAKER:</option>
            <option value="skip">Drop pure-SDH cues</option>
          </select>
        </Field>
        <Field label="Glossary">
          <select className={inputCls} value={gloss ?? ""} onChange={(e) => setGloss(e.target.value ? +e.target.value : null)}>
            <option value="">None</option>
            {glossaries.map((g) => <option key={g.id} value={g.id}>{g.title}</option>)}
          </select>
        </Field>
      </div>
      <div className="flex flex-col md:flex-row gap-3">
        <input className={`${inputCls} flex-1`} placeholder="/media/movies/Film (2024)/Film.en.srt  or  …/Film.mkv" value={path} onChange={(e) => setPath(e.target.value)} />
        <Button kind="primary" busy={busy} disabled={!path.trim()}
          onClick={() => run(() => api.translate({ file_path: path.trim(), output_profile: profile, sdh_mode: sdh, glossary_id: gloss }))}>Translate path</Button>
        <Button onClick={() => fileRef.current?.click()} disabled={busy}>Upload file…</Button>
        <input ref={fileRef} type="file" accept=".srt,.ass,.ssa,.vtt" hidden
          onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) run(() => api.upload(f, { output_profile: profile, sdh_mode: sdh, glossary_id: gloss })); }} />
      </div>
    </Card>
  );
}
