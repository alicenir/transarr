import { createContext, useCallback, useContext, useEffect, useId, useRef, useState, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode } from "react";
import { Link } from "../lib/router";

const PATHS = {
  home: "M4 11 12 4l8 7v8a1 1 0 0 1-1 1h-4v-6H9v6H5a1 1 0 0 1-1-1z",
  film: "M4 5h16v14H4zM8 5v14M16 5v14M4 9.5h4M4 14.5h4M16 9.5h4M16 14.5h4",
  tv: "M3 7h18v12H3zM8 3l4 4 4-4",
  lines: "M4 7h10M17 7h3M4 12h4M11 12h9M4 17h12",
  gear: "M12 15.2a3.2 3.2 0 1 0 0-6.4 3.2 3.2 0 0 0 0 6.4zM12 3v2.500M12 18.500V21M3 12h2.500M18.500 12H21M5.600 5.600l1.800 1.800M16.600 16.600l1.800 1.800M18.400 5.600l-1.800 1.800M7.400 16.600l-1.800 1.800",
  check: "M5 12.500 10 17l9-10", x: "M6 6l12 12M18 6 6 18", warn: "M12 4 21 20H3zM12 10v4M12 17v.1",
  search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM16 16l5 5", plus: "M12 5v14M5 12h14", up: "M6 15l6-6 6 6", down: "M6 9l6 6 6-6",
  back: "M15 5l-7 7 7 7", next: "M9 5l7 7-7 7", refresh: "M20 11a8 8 0 0 0-14.500-4L3 9.500M3 4v5.500h5.500M4 13a8 8 0 0 0 14.500 4l2.500-2.500M21 20v-5.500h-5.500",
  pause: "M8 5v14M16 5v14", person: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c0-4 3.500-7 8-7s8 3 8 7",
  play: "M7 5l12 7-12 7z", stop: "M7 7h10v10H7z", trash: "M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13", edit: "M4 20h4L19 9l-4-4L4 16z",
  download: "M12 4v11M7 11l5 5 5-5M5 20h14", copy: "M9 9h11v11H9zM5 15H4V4h11v1",
  sort: "M7 5v14M4 16l3 3 3-3M13 7h7M13 12h5M13 17h3",
  grid: "M4 4h6.5v6.5H4zM13.5 4H20v6.5h-6.5zM4 13.5h6.5V20H4zM13.5 13.5H20V20h-6.5z", list: "M9 6h11M9 12h11M9 18h11M4 6h.1M4 12h.1M4 18h.1",
  keys: "M3 7h18v11H3zM7 11h.1M11 11h.1M15 11h.1M8 14.5h8",
  chart: "M5 20V11M12 20V4M19 20v-6", clock: "M12 7v5l3 3M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z",
  doc: "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5M9 13h6M9 17h6", menu: "M4 7h16M4 12h16M4 17h16",
  globe: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18",
  link: "M10 14a4.5 4.5 0 0 0 6.4 0l3-3a4.5 4.5 0 0 0-6.4-6.4l-1.5 1.5M14 10a4.5 4.5 0 0 0-6.4 0l-3 3a4.5 4.5 0 0 0 6.4 6.4l1.5-1.5",
  spark: "M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2z", bolt: "M13 3 4 14h7l-1 7 9-11h-7z", bell: "M6 16v-5a6 6 0 0 1 12 0v5l2 2H4zM10 21h4",
  book: "M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3zM5 17a3 3 0 0 1 3-3h11", lock: "M6 11h12v10H6zM9 11V7a3 3 0 0 1 6 0v4", signout: "M10 4H6a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h4M15 8l4 4-4 4M19 12h-9",
  info: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 11v5M12 8v.1", money: "M12 3v18M16.5 6.5H10a3 3 0 0 0 0 6h4a3 3 0 0 1 0 6H7",
  box: "M21 8v13H3V8M1 3h22v5H1zM10 12h4", mic: "M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM19 11a7 7 0 0 1-14 0M12 18v3",
} as const;
export type IconName = keyof typeof PATHS;
export function Icon({ name, size = 20, className = "" }: { name: IconName; size?: number; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden className={`shrink-0 ${className}`}>
      <path d={PATHS[name]} />
    </svg>
  );
}
/** Beside the number of a version that can be installed. */
export const NewBadge = () => <span className="blink ml-1.5 inline-block rounded-chip bg-ok px-2.5 text-base font-semibold text-deep">New</span>;

export const Spinner = ({ size = 18 }: { size?: number }) => (
  <span role="status" aria-label="Loading" className="spin inline-block shrink-0 rounded-full border-2 border-current border-t-transparent opacity-70" style={{ width: size, height: size }} />
);

type Variant = "primary" | "accent" | "soft" | "ghost" | "danger";
const VARIANTS: Record<Variant, string> = {
  primary: "bg-white text-black hover:bg-soft disabled:bg-s2 disabled:text-mute",
  accent: "bg-accent text-deep hover:brightness-110 disabled:bg-s2 disabled:text-mute disabled:hover:brightness-100",
  soft: "bg-s2 hover:bg-s3 disabled:text-mute disabled:hover:bg-s2", ghost: "text-mute hover:bg-s2 hover:text-text disabled:opacity-40",
  danger: "bg-bad text-on-bad hover:brightness-110",
};
export const btnClass = (v: Variant, icon = false) => `inline-flex min-h-12 items-center justify-center gap-2 rounded-ctl font-semibold ${icon ? "w-12 shrink-0" : "px-5"} press text-center ${VARIANTS[v]}`;

export function Button({ variant = "soft", busy, icon, children, className = "", disabled, ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; busy?: boolean; icon?: IconName }) {
  return (
    <button type="button" disabled={disabled || busy} className={`${btnClass(variant, !children)} ${className}`} {...rest}>
      {busy ? <Spinner /> : icon && <Icon name={icon} />}
      {children}
    </button>
  );
}
export const LinkButton = ({ href, variant = "soft", icon, children, className = "" }: { href: string; variant?: Variant; icon?: IconName; children: ReactNode; className?: string }) => (
  <Link href={href} className={`${btnClass(variant)} ${className}`}>{icon && <Icon name={icon} />}{children}</Link>
);

export function Toggle({ checked, onChange, label, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label} title={label} disabled={disabled} onClick={() => onChange(!checked)} className="grid h-12 w-14 shrink-0 place-items-center disabled:opacity-45">
      <span className={`relative h-6 w-11 rounded-full press ${checked ? "bg-accent" : "bg-s4"}`}>
        <span className={`absolute top-1 h-4 w-4 rounded-full transition-all ${checked ? "left-6 bg-deep" : "left-1 bg-soft"}`} />
      </span>
    </button>
  );
}
export function Check({ checked, onChange, label }: { checked: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <label className="grid h-12 w-10 shrink-0 cursor-pointer place-items-center" title={label}>
      <input type="checkbox" aria-label={label} checked={checked} onChange={(e) => onChange(e.target.checked)} className="h-[18px] w-[18px] accent-accent" />
    </label>
  );
}

/** Text input that reports its value when you leave it or press Enter (used by auto-saving settings). */
export function CommitInput({ value, onCommit, ...rest }: Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange"> & { value: string; onCommit: (v: string) => void }) {
  const [v, setV] = useState(value);
  useEffect(() => setV(value), [value]);
  return <input {...rest} className={`field ${rest.className ?? ""}`} value={v} onChange={(e) => setV(e.target.value)} onBlur={() => v !== value && onCommit(v)} onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()} />;
}
export function Labeled({ label, hint, error, children }: { label: string; hint?: ReactNode; error?: string | null; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block font-medium">{label}</label>
      {children(id)}
      {error ? <p role="alert" className="mt-1.5 text-sm text-bad">{error}</p> : hint && <p className="mt-1.5 text-sm text-mute">{hint}</p>}
    </div>
  );
}

export type Tone = "mute" | "ok" | "warn" | "bad" | "accent";
export const TONE: Record<Tone, string> = { mute: "text-mute", ok: "text-ok", warn: "text-warn", bad: "text-bad", accent: "text-accent" };

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="card flex flex-col items-start gap-4">
      <h2>{title}</h2>
      {children && <p className="max-w-[60ch] text-mute">{children}</p>}
      {action}
    </div>
  );
}
export function Problem({ message, retry }: { message: string; retry?: () => void }) {
  return (
    <div role="alert" className="card flex flex-wrap items-center gap-3">
      <Icon name="warn" className="text-bad" />
      <span className="min-w-0 flex-1 break-words">{message}</span>
      {retry && <Button onClick={retry}>Try again</Button>}
    </div>
  );
}
export const Loading = () => <div className="grid place-items-center py-20 text-mute"><Spinner size={28} /></div>;

export function PageHead({ title, help, sub, tabs, back, children }: { title: string; help?: ReactNode; sub?: ReactNode; tabs?: ReactNode; back?: { href: string; label: string }; children?: ReactNode }) {
  useEffect(() => { document.title = `${title} · TransArr`; }, [title]);
  return (
    <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-5">
      <div className="min-w-0 flex-1 basis-72">
        {back && <Link back href={back.href} className="-ml-1 mb-1 inline-flex min-h-11 items-center gap-1 text-mute hover:text-text"><Icon name="back" size={18} />{back.label}</Link>}
        {help ? <div className="flex items-center gap-2"><h1 className="min-w-0 break-words">{title}</h1>{help}</div> : <h1 className="break-words">{title}</h1>}
        {sub && <div role="status" className="mt-2.5 max-w-[760px] text-lg text-mute">{sub}</div>}
      </div>
      {tabs && <div className="w-full sm:hidden">{tabs}</div>}
      {children && <div className="flex flex-wrap gap-3">{children}</div>}
    </header>
  );
}

/** A row of parts to pick one from. On a phone it's one bar as wide as the screen, and never scrolls sideways; from 640px, separate pills. */
export const segBar = "flex w-full flex-wrap gap-1 rounded-ctl bg-s2 p-1 sm:w-auto sm:gap-1.5 sm:rounded-none sm:bg-transparent sm:p-0";
export const segClass = (on: boolean) => `press inline-flex min-h-12 max-w-full min-w-0 flex-auto items-center justify-center rounded-chip px-2 text-sm font-medium sm:flex-none sm:rounded-ctl sm:px-[18px] sm:text-base ${on ? "bg-white text-black" : "text-soft hover:bg-s3 sm:bg-s2"}`;

/** Pick one of a few. `short` is the word used on a phone. */
export function Chips<T extends string>({ value, options, onChange, label }: { value: T; options: { value: T; label: string; short?: string; count?: number }[]; onChange: (v: T) => void; label: string }) {
  return (
    <div role="group" aria-label={label} className={segBar}>
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={o.value === value} onClick={() => onChange(o.value)} className={segClass(o.value === value)}>
          {o.short ? <><span className="truncate sm:hidden">{o.short}</span><span className="hidden truncate sm:inline">{o.label}</span></> : <span className="truncate">{o.label}</span>}
          {o.count ? <span className={`num ml-1.5 sm:ml-2 ${o.value === value ? "text-black/60" : "text-mute"}`}>{o.count.toLocaleString("en")}</span> : null}
        </button>
      ))}
    </div>
  );
}
/** Big choices with a line of explanation. */
export function Choices<T extends string>({ value, options, onChange, label, className = "grid gap-2.5" }: { value: T; options: { value: T; title: string; text: string }[]; onChange: (v: T) => void; label: string; className?: string }) {
  return (
    <div role="group" aria-label={label} className={className}>
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={o.value === value} onClick={() => onChange(o.value)} className={`rounded-ctl p-[18px] text-left press ${o.value === value ? "bg-white text-black" : "bg-s2 text-soft hover:bg-s3"}`}>
          <strong className="mb-1 block text-lg font-semibold">{o.title}</strong>{o.text}
        </button>
      ))}
    </div>
  );
}
export function SearchField({ value, onChange, label, placeholder, wide }: { value: string; onChange: (v: string) => void; label: string; placeholder: string; wide?: boolean }) {
  return (
    <label className={`flex min-h-12 w-full min-w-0 items-center gap-2.5 rounded-ctl bg-s2 px-4 has-focus-visible:outline-3 has-focus-visible:outline-accent ${wide ? "" : "sm:w-[340px]"}`}>
      <Icon name="search" className="text-mute" />
      <input type="search" aria-label={label} placeholder={placeholder} value={value} onChange={(e) => onChange(e.target.value)} className="min-w-0 flex-1 bg-transparent outline-none placeholder:text-[#8e8e97]" />
    </label>
  );
}
export function Bar({ value, tone = "bg-accent", tall, label }: { value: number; tone?: string; tall?: boolean; label?: string }) {
  return (
    <div role={label ? "progressbar" : undefined} aria-hidden={label ? undefined : true} aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(value)} className={`${tall ? "h-3.5" : "h-2"} overflow-hidden rounded-full bg-s2`}>
      <div className={`grow h-full rounded-full ${tone}`} style={{ width: `${Math.min(100, Math.max(0, value))}%` }} />
    </div>
  );
}
export function Modal({ title, onClose, children, footer, wide }: { title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean | "full" }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => { ref.current?.showModal(); }, []);
  return (
    <dialog ref={ref} aria-labelledby={id} className={wide === "full" ? "full" : wide ? "wide" : undefined} onCancel={(e) => { e.preventDefault(); onClose(); }} onMouseDown={(e) => e.target === ref.current && onClose()}>
      <div className="p-5 sm:p-6">
        <div className="mb-4 flex items-start gap-3">
          <h2 id={id} className="min-w-0 flex-1 pt-2 break-words">{title}</h2>
          <Button variant="ghost" icon="x" aria-label="Close" onClick={onClose} />
        </div>
        {children}
        {footer && <div className="mt-6 flex flex-wrap justify-end gap-2">{footer}</div>}
      </div>
    </dialog>
  );
}

// ---------------------------------------------------------------- toasts + confirm
interface Toast { id: number; text: string; tone: "ok" | "bad"; href?: string; hrefLabel?: string; act?: () => unknown; actLabel?: string }
interface Ask { title: string; body?: string; confirm: string; danger?: boolean; done: (v: boolean) => void }
const UiCtx = createContext<{ toast: (text: string, o?: Partial<Omit<Toast, "id" | "text">>) => void; ask: (a: Omit<Ask, "done">) => Promise<boolean> } | null>(null);

export function UiProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [asking, setAsking] = useState<Ask | null>(null);
  const n = useRef(0);
  const box = useRef<HTMLDivElement>(null);
  // Re-open as a popover on every change so toasts sit above any open dialog.
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    if (el.matches(":popover-open")) el.hidePopover();
    if (toasts.length) el.showPopover();
  }, [toasts]);
  const drop = (id: number) => setToasts((l) => l.filter((x) => x.id !== id));
  const toast = useCallback((text: string, o: Partial<Omit<Toast, "id" | "text">> = {}) => {
    const id = ++n.current;
    setToasts((l) => [...l.slice(-3), { id, text, tone: "ok", ...o }]);
    setTimeout(() => drop(id), o.tone === "bad" || o.act ? 9000 : 5000);
  }, []);
  const ask = useCallback((a: Omit<Ask, "done">) => new Promise<boolean>((done) => setAsking({ ...a, done })), []);
  const finish = (v: boolean) => { asking?.done(v); setAsking(null); };
  return (
    <UiCtx.Provider value={{ toast, ask }}>
      {children}
      {asking && (
        <Modal title={asking.title} onClose={() => finish(false)} footer={<>
          <Button onClick={() => finish(false)}>Cancel</Button>
          <Button variant={asking.danger ? "danger" : "primary"} onClick={() => finish(true)}>{asking.confirm}</Button>
        </>}>
          {asking.body && <p className="text-mute">{asking.body}</p>}
        </Modal>
      )}
      <div ref={box} popover="manual" aria-live="polite" className="toasts fixed inset-x-3 top-auto bottom-24 flex-col items-center gap-2 md:bottom-6">
        {toasts.map((t) => (
          <div key={t.id} role={t.tone === "bad" ? "alert" : undefined} className="rise flex max-w-lg items-center gap-3 rounded-ctl bg-s3 py-1.5 pr-1.5 pl-4 shadow-[0_0_50px_#000]">
            <Icon name={t.tone === "ok" ? "check" : "warn"} className={TONE[t.tone]} />
            <span className="min-w-0 flex-1 py-2.5 break-words">{t.text}</span>
            {t.href && <Link href={t.href} className="px-2 py-2.5 font-medium text-accent" onClick={() => drop(t.id)}>{t.hrefLabel ?? "Open"}</Link>}
            {t.act && <button type="button" className="press min-h-11 rounded-ctl px-2 font-medium text-accent" onClick={() => { drop(t.id); void t.act?.(); }}>{t.actLabel ?? "Undo"}</button>}
            <Button variant="ghost" icon="x" aria-label="Dismiss" onClick={() => drop(t.id)} />
          </div>
        ))}
      </div>
    </UiCtx.Provider>
  );
}
export const useUi = () => useContext(UiCtx)!;

/** Run an async action with busy state; failures become a toast. */
export function useAction() {
  const { toast } = useUi();
  const [busy, setBusy] = useState<string | null>(null);
  const run = useCallback(async (key: string, fn: () => Promise<unknown>) => {
    setBusy(key);
    try { await fn(); return true; }
    catch (e) { toast(e instanceof Error ? e.message : String(e), { tone: "bad" }); return false; }
    finally { setBusy(null); }
  }, [toast]);
  return { busy, run };
}
