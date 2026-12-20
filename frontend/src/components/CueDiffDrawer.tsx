import { useCallback, useEffect, useMemo, useState } from "react";
import { api, basename, fmtMs, type Cue, type Job } from "../api/client";
import { Button, Chip, Markup, Sheet, useToast } from "./ui";

type Filter = "all" | "flagged" | "secondary" | "retried";

export default function CueDiffDrawer({ job, onClose, onChanged }: { job: Job | null; onClose: () => void; onChanged: () => void }) {
  const [cues, setCues] = useState<Cue[]>([]);
  const [filter, setFilter] = useState<Filter>("all");
  const [editing, setEditing] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  const load = useCallback(async () => {
    if (!job) return;
    setCues(await api.cues(job.id));
  }, [job]);
  useEffect(() => { setFilter(job && job.flagged_cues > 0 ? "flagged" : "all"); setEditing(null); load(); }, [job, load]);

  const shown = useMemo(() => cues.filter((c) =>
    filter === "all" ? true : filter === "flagged" ? c.status === "flagged" : filter === "secondary" ? c.is_secondary_lang : c.status === "retried"),
  [cues, filter]);
  const counts = useMemo(() => ({
    all: cues.length,
    flagged: cues.filter((c) => c.status === "flagged").length,
    secondary: cues.filter((c) => c.is_secondary_lang).length,
    retried: cues.filter((c) => c.status === "retried").length,
  }), [cues]);

  const save = async (c: Cue) => {
    if (!job) return;
    try {
      const updated = await api.patchCue(job.id, c.id, draft);
      setCues((xs) => xs.map((x) => (x.id === c.id ? updated : x)));
      setEditing(null);
      onChanged();
      toast(`Cue #${c.cue_index} saved — subtitle file rewritten`);
    } catch (e) { toast(String((e as Error).message), "bad"); }
  };

  const retranslate = async () => {
    if (!job) return;
    setBusy(true);
    try {
      await api.retranslateFlagged(job.id);
      toast("Re-translating flagged cues…");
      setTimeout(() => { load(); onChanged(); setBusy(false); }, 2500);
    } catch (e) { toast(String((e as Error).message), "bad"); setBusy(false); }
  };

  const secondary: string[] = job?.detected_secondary_langs_json ? JSON.parse(job.detected_secondary_langs_json) : [];

  return (
    <Sheet open={!!job} onClose={onClose} wide
      title={job ? <span className="flex items-center gap-3 min-w-0"><span className="truncate">{basename(job.output_path)}</span><Chip value={job.status} /></span> : ""}
      footer={job && (
        <>
          {job.flagged_cues > 0 && <Button onClick={retranslate} busy={busy}>Re-translate {job.flagged_cues} flagged</Button>}
          {["completed", "needs_review"].includes(job.status) && (
            <a href={api.downloadUrl(job.id)} className="min-h-[60px] px-5 rounded-2xl bg-accent text-black font-semibold inline-flex items-center">Download</a>
          )}
        </>
      )}>
      {job && (
        <div className="flex flex-col gap-4">
          <div className="flex flex-wrap gap-x-6 gap-y-1 text-sm text-mute">
            <span>Source <b className="text-white">{job.detected_primary_lang ?? "?"}</b></span>
            {secondary.length > 0 && <span>Also detected <b className="text-white">{secondary.join(", ")}</b></span>}
            <span>{job.translated_cues}/{job.total_cues} cues</span>
            <span>{(job.tokens_in + job.tokens_out).toLocaleString()} tokens · ${job.estimated_cost_usd.toFixed(4)}</span>
            {job.error_message && <span className="text-bad">{job.error_message}</span>}
          </div>

          <div className="flex gap-2 overflow-x-auto -mx-1 px-1" role="tablist">
            {(["all", "flagged", "secondary", "retried"] as Filter[]).map((f) => (
              <button key={f} role="tab" aria-selected={filter === f} onClick={() => setFilter(f)}
                className={`min-h-[52px] px-4 rounded-2xl text-sm whitespace-nowrap ${filter === f ? "bg-white text-black font-semibold" : "bg-s2 text-mute hover:text-white"}`}>
                {f} <span className="opacity-60 tabular-nums">{counts[f]}</span>
              </button>
            ))}
          </div>

          <div className="flex flex-col gap-2">
            {shown.length === 0 && <div className="text-mute py-10 text-center">Nothing here.</div>}
            {shown.map((c) => (
              <div key={c.id} className={`rounded-2xl p-4 ${c.status === "flagged" ? "bg-bad/[.06]" : "bg-s2"}`}>
                <div className="flex items-center gap-2 text-xs text-mute mb-3 flex-wrap">
                  <span className="tabular-nums">#{c.cue_index}</span>
                  <span className="tabular-nums">{fmtMs(c.start_ms)} → {fmtMs(c.end_ms)}</span>
                  {c.status !== "ok" && <Chip value={c.status} />}
                  {c.is_secondary_lang && <Chip value="secondary" label={`foreign: ${c.detected_lang}`} />}
                  {c.is_sdh && <Chip value="sdh" label="SDH" />}
                  {c.cache_hit && <Chip value="cache" label="cache" />}
                  {c.flag_reason && <span className={c.status === "flagged" ? "text-bad" : "text-warn"}>{c.flag_reason}</span>}
                </div>
                <div className="grid md:grid-cols-2 gap-3">
                  <div className="text-[15px] leading-relaxed text-mute" dir="auto"><Markup text={c.source_text} /></div>
                  {editing === c.id ? (
                    <div className="flex flex-col gap-2">
                      <textarea dir="rtl" lang="he" autoFocus value={draft} onChange={(e) => setDraft(e.target.value)} rows={3}
                        className="he p-3 text-[17px] leading-relaxed outline-none focus:ring-2 focus:ring-accent/60" />
                      <div className="flex gap-2 justify-end">
                        <Button kind="quiet" onClick={() => setEditing(null)}>Cancel</Button>
                        <Button kind="primary" onClick={() => save(c)} disabled={!draft.trim()}>Save</Button>
                      </div>
                    </div>
                  ) : (
                    <button dir="rtl" lang="he" onClick={() => { setEditing(c.id); setDraft(c.translated_text ?? ""); }}
                      className="he min-h-[60px] text-[17px] leading-relaxed rounded-xl px-3 py-2 -mx-3 -my-2 hover:bg-s3 text-white" title="Tap to edit">
                      {c.translated_text ? <Markup text={c.translated_text} /> : <span className="text-mute">—</span>}
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </Sheet>
  );
}
