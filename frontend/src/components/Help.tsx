import { useEffect, useId, useRef, useState } from "react";
import { Icon } from "./ui";

export interface HelpText { what: string; how: string | string[] }

const GAP = 8;

/** The info button beside a title. A mouse opens it by pointing, everyone can press it; pressed, it stays until Esc or a press elsewhere. */
export function Help({ about, text }: { about: string; text: HelpText }) {
  const id = useId();
  const button = useRef<HTMLButtonElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const timer = useRef(0);
  const [open, setOpen] = useState<false | "peek" | "stay">(false);
  const later = (to: false | "peek", ms: number) => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setOpen((o) => (o === "stay" ? o : to)), ms);
  };
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const shown = !!open;
  useEffect(() => {
    const el = box.current, b = button.current;
    if (!shown || !el || !b) return;
    el.showPopover();
    const place = () => { // under the button, or above it when there is no room; it scrolls along with the page
      const r = b.getBoundingClientRect(), w = el.offsetWidth, h = el.offsetHeight, room = document.documentElement.clientWidth;
      const below = r.bottom + GAP + h <= window.innerHeight || r.top - GAP - h < 0;
      el.style.left = `${window.scrollX + Math.max(12, Math.min(r.left, room - w - 12))}px`;
      el.style.top = `${window.scrollY + (below ? r.bottom + GAP : r.top - GAP - h)}px`;
    };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); setOpen(false); } };
    const away = (e: PointerEvent) => { if (!el.contains(e.target as Node) && !b.contains(e.target as Node)) setOpen(false); };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("keydown", key, true);
    window.addEventListener("pointerdown", away);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("keydown", key, true);
      window.removeEventListener("pointerdown", away);
      if (el.isConnected) el.hidePopover();
    };
  }, [shown]);
  const mouse = (to: false | "peek", ms: number) => (e: React.PointerEvent) => { if (e.pointerType === "mouse") later(to, ms); };
  return (
    <>
      <button ref={button} type="button" aria-label={`Explain ${about}`} aria-expanded={shown} aria-controls={id}
        onPointerEnter={mouse("peek", 150)} onPointerLeave={mouse(false, 250)}
        onClick={() => { window.clearTimeout(timer.current); setOpen((o) => (o === "stay" ? false : "stay")); }}
        className={`press -my-3 grid h-12 w-12 shrink-0 place-items-center rounded-ctl hover:text-text ${shown ? "text-text" : "text-mute"}`}>
        <Icon name="info" />
      </button>
      <div ref={box} id={id} popover="manual" role="note" onPointerEnter={mouse("peek", 0)} onPointerLeave={mouse(false, 250)}
        className="absolute inset-auto m-0 w-[min(380px,calc(100vw-24px))] rounded-ctl bg-s3 p-[18px] text-left text-text shadow-[inset_0_0_0_1px_rgb(255_255_255/0.08),0_16px_40px_rgb(0_0_0/0.6)]">
        <strong className="block font-semibold">What it does</strong>
        <p className="mt-0.5 text-soft">{text.what}</p>
        <strong className="mt-3 block font-semibold">How to use it</strong>
        {typeof text.how === "string" ? <p className="mt-0.5 text-soft">{text.how}</p>
          : <ol className="mt-0.5 grid list-decimal gap-1 pl-5 text-soft">{text.how.map((x) => <li key={x}>{x}</li>)}</ol>}
      </div>
    </>
  );
}
