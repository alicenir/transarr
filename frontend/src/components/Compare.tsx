import { useMemo, useState } from "react";
import { api, useApi, type Service, type Settings } from "../lib/api";
import { bare, clock, money, plural } from "../lib/format";
import { useLangs } from "../lib/langs";
import { Button, Check, Labeled, Modal, Problem, useAction, useUi } from "./ui";

type Result = {
  lines: { position: number; start_ms: number; source: string; now: string | null }[];
  services: { id: number; name: string; model: string; error: string | null; texts: Record<string, { text: string | null; flagged: boolean }>; flagged: number; cost_usd: number; ms: number }[];
  cost_usd: number;
};

/** One scene through several services, side by side. Nothing is written to the subtitle. */
export function CompareDialog({ requestId, start, targetLang, onClose }: { requestId: number; start: number; targetLang: string; onClose: () => void }) {
  const { data: all, error } = useApi<Service[]>("/services");
  const { data: settings } = useApi<Settings>("/settings");
  const usable = useMemo(() => (all ?? []).filter((s) => s.enabled), [all]);
  const [picked, setPicked] = useState<number[] | null>(null);
  const chosen = picked ?? usable.slice(0, 2).map((s) => s.id);
  const [count, setCount] = useState(10);
  const [res, setRes] = useState<Result | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const { busy, run } = useAction();
  const { toast } = useUi();
  const { isRtl } = useLangs();
  const rtl = isRtl(targetLang);
  const go = () => run("go", async () => {
    setProblem(null);
    try { setRes(await api.post<Result>(`/requests/${requestId}/compare`, { service_ids: chosen, start, count })); }
    catch (e) { setProblem(e instanceof Error ? e.message : String(e)); }
  });
  const makeMain = (sid: number, label: string) => run(`main${sid}`, async () => {
    const ids = [sid, ...(all ?? []).sort((a, b) => a.position - b.position).map((s) => s.id).filter((x) => x !== sid)];
    await api.post("/services/reorder", { ids });
    toast(`${label} is now the main service`);
  });
  const off = settings && !settings.compare_enabled;
  return (
    <Modal wide title="Compare services on this scene" onClose={onClose}
      footer={!res && !off && <Button variant="primary" busy={busy === "go"} disabled={!chosen.length} onClick={go}>Translate with {plural(chosen.length, "service")}</Button>}>
      {error && <Problem message={error} />}
      {off && <p className="text-soft">Comparing services is switched off. Turn it on in Settings, AI services.</p>}
      {!off && !res && (
        <div className="flex flex-col gap-5">
          <p className="text-soft">The same lines, with the same names and context, go to each service you pick. Each one is paid for these lines only, and the subtitle doesn't change.</p>
          {usable.length < 2 && <p className="text-warn">Add a second service in Settings to compare. You can still try this one on its own.</p>}
          <ul className="grid gap-1">
            {usable.map((s) => (
              <li key={s.id} className="flex items-center gap-2">
                <Check label={`Use ${s.name}`} checked={chosen.includes(s.id)} onChange={(v) => setPicked(v ? [...chosen, s.id].slice(0, 4) : chosen.filter((x) => x !== s.id))} />
                <span className="font-medium">{s.name}</span><span className="text-mute">{s.model}</span>
              </li>
            ))}
          </ul>
          <Labeled label="Lines from here on">
            {(id) => <input id={id} type="number" className="field max-w-40" min={1} max={30} value={count} onChange={(e) => setCount(Math.max(1, Math.min(30, Number(e.target.value) || 1)))} />}
          </Labeled>
          {problem && <Problem message={problem} />}
        </div>
      )}
      {res && (
        <div className="flex flex-col gap-6">
          <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {res.services.map((s) => (
              <li key={s.id} className="flex flex-col gap-2 rounded-ctl p-4 shadow-[inset_0_0_0_1px_var(--color-s3)]">
                <span className="font-semibold">{s.name} <span className="font-normal text-mute">{s.model}</span></span>
                {s.error ? <span className="text-bad">{s.error}</span>
                  : <span className="text-soft">{money(s.cost_usd)}, {(s.ms / 1000).toFixed(1)} s{s.flagged ? `, ${plural(s.flagged, "line")} failed the checks` : ", every line passed"}</span>}
                {!s.error && <Button className="self-start" busy={busy === `main${s.id}`} onClick={() => void makeMain(s.id, s.name)}>Make it the main service</Button>}
              </li>
            ))}
          </ul>
          <ol className="flex flex-col gap-4">
            {res.lines.map((l) => (
              <li key={l.position} className="flex flex-col gap-1.5 border-t border-line pt-4">
                <span className="flex justify-between gap-3 text-mute"><span className="min-w-0 break-words">{bare(l.source)}</span><span className="num shrink-0">{clock(l.start_ms)}</span></span>
                <dl className="grid gap-x-4 gap-y-1.5 sm:grid-cols-[minmax(120px,auto)_1fr]">
                  <dt className="text-sm text-mute sm:pt-1">Now</dt>
                  <dd dir={rtl ? "rtl" : "ltr"} lang={targetLang} className="text-lg whitespace-pre-line text-soft">{l.now ? bare(l.now) : "…"}</dd>
                  {res.services.filter((s) => !s.error).map((s) => {
                    const t = s.texts[String(l.position)];
                    return [
                      <dt key={`n${s.id}`} className="text-sm text-mute sm:pt-1">{s.name}</dt>,
                      <dd key={`t${s.id}`} dir={rtl ? "rtl" : "ltr"} lang={targetLang} className={`text-lg font-medium whitespace-pre-line ${t?.flagged ? "text-warn" : ""}`}>{t?.text ? bare(t.text) : "…"}</dd>,
                    ];
                  })}
                </dl>
              </li>
            ))}
          </ol>
          <p className="text-mute">This comparison cost {money(res.cost_usd)}. It counts toward this month's spending.</p>
        </div>
      )}
    </Modal>
  );
}
