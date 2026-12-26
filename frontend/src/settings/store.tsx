import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { CommitInput, Icon, Labeled, Loading, Problem, Spinner, Toggle } from "../components/ui";
import { api, errText, useApi, type Settings } from "../lib/api";
import { Help, type HelpText } from "../components/Help";

/** Settings values as the API accepts them: secrets are written as plain strings and never read back. */
export type Patch = { [K in keyof Settings]?: Settings[K] extends { set: boolean } ? string : Settings[K] };
type Pill = { state: "idle" | "saving" | "saved" } | { state: "error"; text: string };

interface Store { s: Settings; save: (p: Patch) => Promise<boolean>; reload: () => Promise<void>; pill: Pill }
const Ctx = createContext<Store | null>(null);

export function SettingsProvider({ children }: { children: ReactNode }) {
  const { data, error, reload, setData } = useApi<Settings>("/settings");
  const [pill, setPill] = useState<Pill>({ state: "idle" });
  const timer = useRef(0);
  useEffect(() => () => clearTimeout(timer.current), []);
  const save = useCallback(async (p: Patch) => {
    clearTimeout(timer.current);
    setPill({ state: "saving" });
    try {
      const r = await api.patch<{ settings: Settings }>("/settings", p);
      setData(r.settings);
      window.dispatchEvent(new Event("transarr:settings"));
      setPill({ state: "saved" });
      timer.current = window.setTimeout(() => setPill({ state: "idle" }), 2500);
      return true;
    } catch (e) {
      setPill({ state: "error", text: errText(e) });
      setData((d) => d && { ...d }); // re-render so inputs fall back to the stored value
      return false;
    }
  }, [setData]);
  if (error && !data) return <Problem message={error} retry={reload} />;
  if (!data) return <Loading />;
  return <Ctx.Provider value={{ s: data, save, reload, pill }}>{children}</Ctx.Provider>;
}
export const useSettings = () => useContext(Ctx)!;

export function SavePill() {
  const { pill } = useSettings();
  return (
    <div aria-live="polite" className="flex min-h-10 items-center">
      {pill.state === "saving" && <span className="flex items-center gap-2 px-2 text-mute"><Spinner size={14} />Saving</span>}
      {pill.state === "saved" && <span className="flex items-center gap-1.5 px-2 text-ok"><Icon name="check" size={16} />Saved</span>}
      {pill.state === "error" && <span className="flex items-center gap-1.5 px-2 text-bad"><Icon name="warn" size={16} />Not saved: {pill.text}</span>}
    </div>
  );
}

export function Card({ title, badge, help, sub, action, children }: { title: string; badge?: ReactNode; help: HelpText; sub?: ReactNode; action?: ReactNode; children: ReactNode }) {
  return (
    <section className="card">
      <div className="mb-4 flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1 basis-56">
          <div className="flex items-center gap-1"><h2 className="min-w-0">{title}{badge && <> {badge}</>}</h2><Help about={title} text={help} /></div>
          {sub && <div className="mt-1.5 max-w-[65ch] text-mute">{sub}</div>}
        </div>
        {action}
      </div>
      <div className="grid gap-5">{children}</div>
    </section>
  );
}

type KeysOf<T> = { [K in keyof Settings]: Settings[K] extends T ? K : never }[keyof Settings];

export function SwitchRow({ k, label, hint }: { k: KeysOf<boolean>; label: string; hint?: ReactNode }) {
  const { s, save } = useSettings();
  return (
    <div className="flex items-start gap-3">
      <div className="min-w-0 flex-1 pt-3">
        <div className="font-medium">{label}</div>
        {hint && <div className="mt-0.5 max-w-[60ch] text-sm text-mute">{hint}</div>}
      </div>
      <Toggle label={label} checked={s[k] as boolean} onChange={(v) => save({ [k]: v })} />
    </div>
  );
}

export function NumberRow({ k, label, hint, min, max, step = 1 }: { k: KeysOf<number>; label: string; hint?: ReactNode; min: number; max: number; step?: number }) {
  const { s, save } = useSettings();
  const [bad, setBad] = useState<string | null>(null);
  return (
    <Labeled label={label} hint={hint} error={bad}>
      {(id) => (
        <CommitInput id={id} type="number" inputMode="decimal" min={min} max={max} step={step} className="max-w-40" aria-invalid={!!bad} value={String(s[k])} onCommit={(v) => {
          const n = Number(v);
          if (v.trim() === "" || Number.isNaN(n) || n < min || n > max) return setBad(`Enter a number from ${min} to ${max}.`);
          setBad(null);
          void save({ [k]: n });
        }} />
      )}
    </Labeled>
  );
}

export function SelectRow({ k, label, hint, options }: { k: KeysOf<string>; label: string; hint?: ReactNode; options: [string, string][] }) {
  const { s, save } = useSettings();
  return (
    <Labeled label={label} hint={hint}>
      {(id) => (
        <select id={id} className="field max-w-md" value={s[k] as string} onChange={(e) => save({ [k]: e.target.value })}>
          {options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
      )}
    </Labeled>
  );
}

const PRESETS: [string, string][] = [
  ["*/15 * * * *", "Every 15 minutes"], ["15 * * * *", "Every hour"], ["0 */6 * * *", "Every 6 hours"],
  ["0 */12 * * *", "Every 12 hours"], ["0 4 * * *", "Every night at 04:00"], ["0 4 * * 0", "Every Sunday at 04:00"],
];
/** `manual` adds a choice without a schedule. */
export function ScheduleRow({ k, label, manual }: { k: "automation_schedule" | "backup_schedule" | "folders_schedule"; label: string; manual?: string }) {
  const { s, save } = useSettings();
  const options: [string, string][] = manual ? [...PRESETS, ["", manual]] : PRESETS;
  const known = options.some(([v]) => v === s[k]);
  const [custom, setCustom] = useState(!known);
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <Labeled label={label}>
        {(id) => (
          <select id={id} className="field" value={custom ? "custom" : s[k]} onChange={(e) => { setCustom(e.target.value === "custom"); if (e.target.value !== "custom") void save({ [k]: e.target.value }); }}>
            {options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            <option value="custom">Custom schedule</option>
          </select>
        )}
      </Labeled>
      {custom && <Labeled label="Cron expression" hint="Minute, hour, day, month, weekday.">{(id) => <CommitInput id={id} spellCheck={false} value={s[k]} onCommit={(v) => save({ [k]: v.trim() })} />}</Labeled>}
    </div>
  );
}
