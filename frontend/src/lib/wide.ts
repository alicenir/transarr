import { useSyncExternalStore } from "react";

const WIDE = window.matchMedia("(min-width: 1024px)");
/** Is there room for a second menu beside the page? */
export const useWide = () => useSyncExternalStore((f) => { WIDE.addEventListener("change", f); return () => WIDE.removeEventListener("change", f); }, () => WIDE.matches);
