import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";

type BtnKind = "primary" | "ghost" | "danger" | "quiet";
const BTN: Record<BtnKind, string> = {
  primary: "bg-accent text-black font-semibold hover:brightness-110",
  ghost: "bg-s2 text-white hover:bg-s3",
  danger: "bg-bad/15 text-bad hover:bg-bad/25",
  quiet: "bg-transparent text-mute hover:text-white hover:bg-s2",
};

export function Button({
  kind = "ghost", children, className = "", busy, ...rest
}: React.ButtonHTMLAttributes<HTMLButtonElement> & { kind?: BtnKind; busy?: boolean }) {
  return (
    <button
      {...rest}
      disabled={rest.disabled || busy}
      className={`min-h-[60px] px-5 rounded-2xl text-[15px] transition active:scale-[.98] disabled:opacity-40 disabled:pointer-events-none inline-flex items-center justify-center gap-2 ${BTN[kind]} ${className}`}
    >
      {busy && <span className="size-4 rounded-full border-2 border-current border-t-transparent animate-spin" />}
      {children}
    </button>
  );
}

const CHIP: Record<string, string> = {
  completed: "bg-ok/15 text-ok", ok: "bg-ok/15 text-ok", translate: "bg-ok/15 text-ok",
  needs_review: "bg-warn/15 text-warn", retried: "bg-warn/15 text-warn",
  failed: "bg-bad/15 text-bad", flagged: "bg-bad/15 text-bad",
  queued: "bg-s3 text-mute", skip: "bg-s3 text-mute", pending: "bg-s3 text-mute",
  parsing: "bg-accent/15 text-accent", translating: "bg-accent/15 text-accent", validating: "bg-accent/15 text-accent",
};
export function Chip({ value, label }: { value: string; label?: string }) {
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium whitespace-nowrap ${CHIP[value] ?? "bg-s3 text-mute"}`}>
      {["parsing", "translating", "validating"].includes(value) && <span className="size-1.5 rounded-full bg-current animate-pulse" />}
      {label ?? value.replace(/_/g, " ")}
    </span>
  );
}

export function Card({ children, className = "", ...rest }: React.HTMLAttributes<HTMLDivElement>) {
  return <div {...rest} className={`bg-s1 rounded-3xl p-5 ${className}`}>{children}</div>;
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="flex flex-col gap-2">
      <span className="text-sm text-mute">{label}</span>
      {children}
      {hint && <span className="text-xs text-mute/70">{hint}</span>}
    </label>
  );
}

export const inputCls = "h-[60px] px-4 w-full outline-none focus:ring-2 focus:ring-accent/60 text-[15px]";

export function Toggle({ checked, onChange, label, hint }: { checked: boolean; onChange: (v: boolean) => void; label: string; hint?: string }) {
  return (
    <button type="button" role="switch" aria-checked={checked} onClick={() => onChange(!checked)}
      className="min-h-[64px] w-full flex items-center justify-between gap-4 px-4 rounded-2xl bg-s2 hover:bg-s3 text-left">
      <span className="flex flex-col">
        <span className="text-[15px]">{label}</span>
        {hint && <span className="text-xs text-mute">{hint}</span>}
      </span>
      <span className={`relative h-8 w-14 shrink-0 rounded-full transition ${checked ? "bg-accent" : "bg-s3"}`}>
        <span className={`absolute top-1 size-6 rounded-full bg-white transition-all ${checked ? "left-7" : "left-1"}`} />
      </span>
    </button>
  );
}

/** Bottom sheet on mobile, side drawer / centered dialog on desktop. */
export function Sheet({ open, onClose, title, children, wide, footer }: {
  open: boolean; onClose: () => void; title: ReactNode; children: ReactNode; wide?: boolean; footer?: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    document.body.style.overflow = "hidden";
    ref.current?.focus();
    return () => { window.removeEventListener("keydown", onKey); document.body.style.overflow = ""; };
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-end md:items-stretch md:justify-end">
      <div className="absolute inset-0 bg-black/80 backdrop-blur-sm" onClick={onClose} />
      <div ref={ref} tabIndex={-1} role="dialog" aria-modal="true"
        className={`relative bg-s1 w-full ${wide ? "md:max-w-5xl" : "md:max-w-xl"} max-h-[92dvh] md:max-h-none md:h-full rounded-t-3xl md:rounded-none flex flex-col outline-none`}>
        <div className="flex items-center justify-between gap-3 px-5 h-[72px] shrink-0">
          <div className="text-lg font-semibold truncate">{title}</div>
          <button onClick={onClose} aria-label="Close" className="size-[60px] -mr-3 rounded-2xl text-2xl text-mute hover:text-white hover:bg-s2">×</button>
        </div>
        <div className="flex-1 overflow-y-auto px-5 pb-5">{children}</div>
        {footer && <div className="shrink-0 px-5 py-4 bg-s1 flex gap-3 justify-end">{footer}</div>}
      </div>
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="py-16 text-center flex flex-col items-center gap-3">
      <div className="text-lg">{title}</div>
      {children && <div className="text-mute text-sm max-w-md">{children}</div>}
    </div>
  );
}

export function Stat({ label, value, tone }: { label: string; value: ReactNode; tone?: "ok" | "warn" | "bad" }) {
  const t = tone === "ok" ? "text-ok" : tone === "warn" ? "text-warn" : tone === "bad" ? "text-bad" : "text-white";
  return (
    <div className="bg-s1 rounded-3xl px-5 py-4 min-w-0">
      <div className="text-xs text-mute uppercase tracking-wider">{label}</div>
      <div className={`text-2xl font-semibold mt-1 tabular-nums ${t}`}>{value}</div>
    </div>
  );
}

// ------------------------------------------------------------------ toasts
type Toast = { id: number; msg: string; tone: "ok" | "bad" };
const ToastCtx = createContext<(msg: string, tone?: "ok" | "bad") => void>(() => {});
export const useToast = () => useContext(ToastCtx);
export function ToastHost({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const push = useCallback((msg: string, tone: "ok" | "bad" = "ok") => {
    const id = Date.now() + Math.random();
    setItems((x) => [...x, { id, msg, tone }]);
    setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), 4500);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="fixed z-[60] bottom-24 md:bottom-6 left-1/2 -translate-x-1/2 flex flex-col gap-2 w-[min(92vw,480px)]" aria-live="polite">
        {items.map((t) => (
          <div key={t.id} className={`px-5 py-4 rounded-2xl bg-s2 shadow-2xl text-sm ${t.tone === "bad" ? "text-bad" : "text-white"}`}>{t.msg}</div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

// ------------------------------------------------------------------ markup
/** Render subtitle markup (<i><b><u>, \n) as React nodes — never as raw HTML. */
export function Markup({ text }: { text: string }) {
  const parts = text.split(/(<\/?[ibu]>|\n)/i);
  const state = { i: false, b: false, u: false };
  const out: ReactNode[] = [];
  parts.forEach((p, idx) => {
    const m = p.match(/^<(\/?)([ibu])>$/i);
    if (m) { state[m[2].toLowerCase() as "i" | "b" | "u"] = !m[1]; return; }
    if (p === "\n") { out.push(<br key={idx} />); return; }
    if (!p) return;
    const cls = `${state.i ? "italic" : ""} ${state.b ? "font-bold" : ""} ${state.u ? "underline" : ""}`.trim();
    out.push(cls ? <span key={idx} className={cls}>{p}</span> : <span key={idx}>{p}</span>);
  });
  return <>{out}</>;
}

export function usePoll(fn: () => void, ms: number, deps: unknown[] = []) {
  useEffect(() => {
    fn();
    const t = setInterval(() => { if (!document.hidden) fn(); }, ms);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
}
