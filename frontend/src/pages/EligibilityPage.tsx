import { useCallback, useEffect, useState } from "react";
import { api, ago, type ArrInstance, type Eligibility, type SyncRun } from "../api/client";
import ArrModal from "../components/ArrModal";
import EligibilityTable, { REASONS } from "../components/EligibilityTable";
import { Button, Card, Empty, Sheet, Stat, inputCls, useToast } from "../components/ui";

export default function EligibilityPage({ onOpenJob }: { onOpenJob: (id: number) => void }) {
  const [instances, setInstances] = useState<ArrInstance[]>([]);
  const [rows, setRows] = useState<Eligibility[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [total, setTotal] = useState(0);
  const [decision, setDecision] = useState("");
  const [q, setQ] = useState("");
  const [modal, setModal] = useState<{ open: boolean; inst: ArrInstance | null }>({ open: false, inst: null });
  const [busy, setBusy] = useState<string | null>(null);
  const [dry, setDry] = useState<SyncRun | null>(null);
  const toast = useToast();

  const loadInstances = useCallback(() => api.arr().then(setInstances).catch(() => {}), []);
  const loadRows = useCallback(async () => {
    try {
      const r = await api.eligibility({ decision: decision || undefined, q: q || undefined, limit: 300 });
      setRows(r.items); setCounts(r.counts); setTotal(r.total);
    } catch { /* ignore */ }
  }, [decision, q]);
  useEffect(() => { loadInstances(); }, [loadInstances]);
  useEffect(() => { const t = setTimeout(loadRows, 250); return () => clearTimeout(t); }, [loadRows]);

  const sync = async (inst: ArrInstance, dryRun: boolean) => {
    setBusy(`${inst.id}:${dryRun}`);
    try {
      const run = await api.syncArr(inst.id, dryRun);
      if (dryRun) setDry(run);
      else toast(`${inst.name}: ${run.items_checked} checked · ${run.queued_count} queued · ${run.skipped_count} skipped`);
      loadRows(); loadInstances();
    } catch (e) { toast((e as Error).message, "bad"); } finally { setBusy(null); }
  };
  const test = async (inst: ArrInstance) => {
    setBusy(`${inst.id}:test`);
    const r = await api.testArr(inst.id).catch((e) => ({ ok: false, message: String(e.message) }));
    toast(`${inst.name}: ${r.message}`, r.ok ? "ok" : "bad");
    setBusy(null);
  };

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold">Sources</h2>
        <Button kind="primary" onClick={() => setModal({ open: true, inst: null })}>+ Add</Button>
      </div>
      {instances.length === 0 ? (
        <Card><Empty title="No Radarr / Sonarr connected">Connect an instance to evaluate your library. Add Bazarr to use the "wanted" gate and automatic disk rescans.</Empty></Card>
      ) : (
        <div className="grid md:grid-cols-2 gap-3">
          {instances.map((i) => (
            <Card key={i.id} className="flex flex-col gap-3">
              <div className="flex items-start justify-between gap-3">
                <button className="text-left min-h-[48px]" onClick={() => setModal({ open: true, inst: i })}>
                  <div className="font-semibold">{i.name} <span className="text-xs text-mute capitalize ml-1">{i.kind}</span>{!i.enabled && <span className="text-xs text-warn ml-2">disabled</span>}</div>
                  <div className="text-xs text-mute">{i.base_url} · synced {ago(i.last_synced_at)}</div>
                  {i.last_error && <div className="text-xs text-bad mt-1">{i.last_error}</div>}
                </button>
              </div>
              <div className="flex gap-2 flex-wrap">
                <Button onClick={() => test(i)} busy={busy === `${i.id}:test`}>Test</Button>
                {i.kind !== "bazarr" && <>
                  <Button onClick={() => sync(i, true)} busy={busy === `${i.id}:true`}>Dry run</Button>
                  <Button kind="primary" onClick={() => sync(i, false)} busy={busy === `${i.id}:false`}>Sync &amp; queue</Button>
                </>}
              </div>
            </Card>
          ))}
        </div>
      )}

      <div className="grid grid-cols-3 gap-3">
        <Stat label="Translate" value={counts.translate ?? 0} tone="ok" />
        <Stat label="Skip" value={counts.skip ?? 0} />
        <Stat label="Review" value={counts.needs_review ?? 0} tone={counts.needs_review ? "warn" : undefined} />
      </div>

      <div className="flex flex-col md:flex-row gap-2">
        <div className="flex gap-2 overflow-x-auto">
          {[["", "All"], ["translate", "Translate"], ["skip", "Skip"], ["needs_review", "Review"]].map(([id, label]) => (
            <button key={id} onClick={() => setDecision(id)}
              className={`min-h-[56px] px-5 rounded-2xl text-sm whitespace-nowrap ${decision === id ? "bg-white text-black font-semibold" : "bg-s1 text-mute hover:text-white"}`}>{label}</button>
          ))}
        </div>
        <input className={`${inputCls} md:max-w-sm md:ml-auto`} placeholder="Search title or path…" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>

      {rows.length === 0 ? <Empty title="Nothing evaluated yet">Run "Sync &amp; queue" on a source. Use "Dry run" first to preview decisions without queuing anything.</Empty> : (
        <>
          <div className="text-xs text-mute">{rows.length} of {total}</div>
          <EligibilityTable rows={rows} onOpenJob={onOpenJob}
            onOverride={async (r, v) => {
              try { await api.overrideEligibility(r.id, v); toast(v ? `Forced: ${r.title}` : `Override removed: ${r.title}`); loadRows(); }
              catch (e) { toast((e as Error).message, "bad"); }
            }}
            onQueue={async (r) => {
              try { const u = await api.queueEligibility(r.id); toast(`Queued job #${u.job_id}`); loadRows(); }
              catch (e) { toast((e as Error).message, "bad"); }
            }} />
        </>
      )}

      <DryRunSheet run={dry} onClose={() => setDry(null)} />
      <ArrModal open={modal.open} inst={modal.inst} onClose={() => setModal({ open: false, inst: null })} onSaved={loadInstances} />
    </div>
  );
}

function DryRunSheet({ run, onClose }: { run: SyncRun | null; onClose: () => void }) {
  const s = run?.summary_json ? JSON.parse(run.summary_json) : null;
  return (
    <Sheet open={!!run} onClose={onClose} wide title="Dry run — nothing was queued">
      {run && s && (
        <div className="flex flex-col gap-5">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <Stat label="Checked" value={run.items_checked} />
            <Stat label="Would translate" value={run.queued_count} tone="ok" />
            <Stat label="Would skip" value={run.skipped_count} />
            <Stat label="Errors" value={run.error_count} tone={run.error_count ? "bad" : undefined} />
          </div>
          <div className="flex flex-wrap gap-2">
            {Object.entries(s.reasons as Record<string, number>).map(([k, v]) => (
              <span key={k} className="px-3 py-2 rounded-xl bg-s2 text-sm">{REASONS[k] ?? k} <b className="ml-1 tabular-nums">{v}</b></span>
            ))}
          </div>
          {(s.errors as string[]).map((e, i) => <div key={i} className="text-sm text-bad">{e}</div>)}
          <div className="flex flex-col gap-1">
            {(s.items as { title: string; decision: string; reason: string; source: string | null }[]).map((it, i) => (
              <div key={i} className="flex items-center gap-3 px-4 py-3 bg-s2 rounded-xl text-sm">
                <span className={`size-2 rounded-full shrink-0 ${it.decision === "translate" ? "bg-ok" : it.decision === "needs_review" ? "bg-warn" : "bg-s3"}`} />
                <span className="truncate flex-1">{it.title}</span>
                <span className="text-mute text-xs whitespace-nowrap">{REASONS[it.reason] ?? it.reason}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </Sheet>
  );
}
