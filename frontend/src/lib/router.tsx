import { useEffect, useSyncExternalStore, type AnchorHTMLAttributes, type MouseEvent } from "react";

const subs = new Set<() => void>();
const notify = () => subs.forEach((f) => f());
const here = () => location.pathname + location.search;

/** How far down each page was, so going back lands on the same spot. */
const spots = new Map<string, number>(JSON.parse(sessionStorage.getItem("transarr:spots") ?? "[]"));
let cameBack = false;
history.scrollRestoration = "manual";
let frame = 0;
window.addEventListener("scroll", () => {
  cancelAnimationFrame(frame);
  frame = requestAnimationFrame(() => spots.set(here(), window.scrollY));
}, { passive: true });
window.addEventListener("pagehide", () => sessionStorage.setItem("transarr:spots", JSON.stringify([...spots].slice(-40))));
window.addEventListener("popstate", () => { cameBack = true; notify(); });

export function navigate(to: string, replace = false) {
  if (to === here()) return;
  if (replace) {
    spots.delete(to);
    history.replaceState(history.state, "", to);
  } else {
    spots.set(here(), window.scrollY);
    history.pushState({ prev: here() }, "", to);
  }
  cameBack = false;
  notify();
  if (!replace) window.scrollTo(0, 0);
}

/** Back to a page: the browser's back when that is where we came from, so its filters and spot are kept. */
export function goBack(href: string) {
  const prev: string | undefined = history.state?.prev;
  if (prev && prev.split("?")[0] === href.split("?")[0]) history.back();
  else navigate(href);
}

/** Put the page back where it was when someone comes back to it, once its content is there. */
export function useScrollMemory(ready: boolean) {
  useEffect(() => {
    if (!ready || !cameBack) return;
    cameBack = false;
    const y = spots.get(here());
    if (!y) return;
    window.scrollTo(0, y);
    const t = requestAnimationFrame(() => window.scrollTo(0, y)); // lazy rows get their height a frame later
    return () => cancelAnimationFrame(t);
  }, [ready]);
}

export function useLocation() {
  const url = useSyncExternalStore((f) => { subs.add(f); return () => subs.delete(f); }, here);
  const [path, search = ""] = url.split("?");
  return { path, query: new URLSearchParams(search) };
}
/** Change some query keys in place (null removes); resets paging unless page itself is set. */
export function setQuery(changes: Record<string, string | null>) {
  const q = new URLSearchParams(location.search);
  if (!("page" in changes)) q.delete("page");
  for (const [k, v] of Object.entries(changes)) v === null || v === "" ? q.delete(k) : q.set(k, v);
  const s = q.toString();
  navigate(location.pathname + (s ? `?${s}` : ""), true);
}
export function Link({ href, onClick, back, ...rest }: AnchorHTMLAttributes<HTMLAnchorElement> & { href: string; back?: boolean }) {
  const click = (e: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(e);
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    if (back) goBack(href);
    else navigate(href);
  };
  return <a href={href} onClick={click} {...rest} />;
}
