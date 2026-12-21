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
  play: "M7 5l12 7-12 7z", stop: "M7 7h10v10H7z", trash: "M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13", edit: "M4 20h4L19 9l-4-4L4 16z",
  download: "M12 4v11M7 11l5 5 5-5M5 20h14", copy: "M9 9h11v11H9zM5 15H4V4h11v1",
} as const;
export type IconName = keyof typeof PATHS;
export function Icon({ name, size = 20, className = "" }: { name: IconName; size?: number; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden className={`shrink-0 ${className}`}>
      <path d={PATHS[name]} />
    </svg>
  );
}
export const Spinner = ({ size = 18 }: { size?: number }) => (
  <span role="status" aria-label="Loading" className="spin inline-block shrink-0 rounded-full border-2 border-current border-t-transparent opacity-70" style={{ width: size, height: size }} />
);

type Variant = "primary" | "soft" | "ghost" | "danger";
const VARIANTS: Record<Variant, string> = {
  primary: "bg-accent text-black font-semibold enabled:hover:brightness-110 disabled:bg-s2 disabled:text-mute",
  soft: "bg-s2 hover:bg-s3 disabled:text-mute disabled:hover:bg-s2", ghost: "text-mute hover:bg-s2 hover:text-text disabled:opacity-40", danger: "bg-s2 text-bad hover:bg-s3",
};
const btnClass = (v: Variant, icon: boolean) => `inline-flex min-h-12 items-center justify-center gap-2 rounded-xl ${icon ? "w-12" : "px-4"} whitespace-nowrap transition-colors ${VARIANTS[v]}`;

export function Button({ variant = "soft", busy, icon, children, className = "", disabled, ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; busy?: boolean; icon?: IconName }) {
  return (
    <button type="button" disabled={disabled || busy} className={`${btnClass(variant, !children)} ${className}`} {...rest}>
      {busy ? <Spinner /> : icon && <Icon name={icon} />}
      {children}
    </button>
  );
}
export const LinkButton = ({ href, variant = "soft", icon, children }: { href: string; variant?: Variant; icon?: IconName; children: ReactNode }) => (
  <Link href={href} className={btnClass(variant, false)}>{icon && <Icon name={icon} />}{children}</Link>
);

export function Toggle({ checked, onChange, label, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label} title={label} disabled={disabled} onClick={() => onChange(!checked)} className="grid h-12 w-14 shrink-0 place-items-center disabled:opacity-45">
      <span className={`relative h-6 w-11 rounded-full transition-colors ${checked ? "bg-accent/30" : "bg-s3"}`}>
        <span className={`absolute top-1 h-4 w-4 rounded-full transition-all ${checked ? "left-6 bg-accent" : "left-1 bg-mute"}`} />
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
    <div className="flex flex-col items-start gap-3 rounded-2xl bg-s1 p-6 sm:p-8">
      <h2 className="text-lg font-semibold">{title}</h2>
      {children && <p className="max-w-[60ch] text-mute">{children}</p>}
      {action}
    </div>
  );
}
export function Problem({ message, retry }: { message: string; retry?: () => void }) {
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 rounded-2xl bg-s1 p-4">
      <Icon name="warn" className="text-bad" />
      <span className="min-w-0 flex-1 break-words">{message}</span>
      {retry && <Button onClick={retry}>Try again</Button>}
    </div>
  );
}
export const Loading = () => <div className="grid place-items-center py-20 text-mute"><Spinner size={28} /></div>;

export function PageHead({ title, sub, back, children }: { title: string; sub?: ReactNode; back?: { href: string; label: string }; children?: ReactNode }) {
  useEffect(() => { document.title = `${title} · TransArr`; }, [title]);
  return (
    <header className="mb-5 flex flex-wrap items-center gap-x-4 gap-y-3">
      <div className="min-w-0 flex-1 basis-44">
        {back && <Link href={back.href} className="-ml-1 inline-flex min-h-8 items-center gap-1 text-sm text-mute hover:text-text"><Icon name="back" size={16} />{back.label}</Link>}
        <h1 className="text-2xl font-bold break-words">{title}</h1>
        {sub && <div className="mt-0.5 text-mute">{sub}</div>}
      </div>
      {children && <div className="flex flex-wrap gap-2">{children}</div>}
    </header>
  );
}

export function Chips({ value, options, onChange, label }: { value: string; options: { value: string; label: string; count?: number }[]; onChange: (v: string) => void; label: string }) {
  return (
    <div role="group" aria-label={label} className="-mx-4 flex gap-1.5 overflow-x-auto px-4 [scrollbar-width:none] sm:mx-0 sm:flex-wrap sm:px-0">
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={o.value === value} onClick={() => onChange(o.value)} className={`min-h-11 shrink-0 rounded-xl px-3.5 whitespace-nowrap transition-colors ${o.value === value ? "bg-s3 font-medium text-text" : "text-mute hover:bg-s2"}`}>
          {o.label}{o.count ? <span className="num ml-1.5 text-mute">{o.count}</span> : null}
        </button>
      ))}
    </div>
  );
}
export function Pager({ page, size, total, onPage }: { page: number; size: number; total: number; onPage: (p: number) => void }) {
  const pages = Math.ceil(total / size);
  if (pages <= 1) return null;
  return (
    <nav aria-label="Pages" className="mt-4 flex items-center justify-center gap-3">
      <Button icon="back" aria-label="Previous page" disabled={page <= 1} onClick={() => onPage(page - 1)} />
      <span className="num text-mute">{page} of {pages}</span>
      <Button icon="next" aria-label="Next page" disabled={page >= pages} onClick={() => onPage(page + 1)} />
    </nav>
  );
}

export function Modal({ title, onClose, children, footer }: { title: string; onClose: () => void; children: ReactNode; footer?: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => { ref.current?.showModal(); }, []);
  return (
    <dialog ref={ref} aria-labelledby={id} onCancel={(e) => { e.preventDefault(); onClose(); }} onMouseDown={(e) => e.target === ref.current && onClose()}>
      <div className="p-5 sm:p-6">
        <div className="mb-4 flex items-start gap-3">
          <h2 id={id} className="min-w-0 flex-1 pt-2 text-xl font-semibold break-words">{title}</h2>
          <Button variant="ghost" icon="x" aria-label="Close" onClick={onClose} />
        </div>
        {children}
        {footer && <div className="mt-6 flex flex-wrap justify-end gap-2">{footer}</div>}
      </div>
    </dialog>
  );
}

// ---------------------------------------------------------------- toasts + confirm
interface Toast { id: number; text: string; tone: "ok" | "bad"; href?: string; hrefLabel?: string }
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
    setTimeout(() => drop(id), o.tone === "bad" ? 9000 : 5000);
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
      <div ref={box} popover="manual" aria-live="polite" className="toasts fixed inset-x-3 top-auto bottom-20 flex-col items-center gap-2 md:bottom-6">
        {toasts.map((t) => (
          <div key={t.id} role={t.tone === "bad" ? "alert" : undefined} className="rise flex max-w-lg items-center gap-3 rounded-xl bg-s3 py-1 pr-1 pl-4 shadow-xl shadow-black">
            <Icon name={t.tone === "ok" ? "check" : "warn"} className={TONE[t.tone]} />
            <span className="min-w-0 flex-1 py-2.5 break-words">{t.text}</span>
            {t.href && <Link href={t.href} className="px-2 py-2.5 font-medium text-accent" onClick={() => drop(t.id)}>{t.hrefLabel ?? "Open"}</Link>}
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
