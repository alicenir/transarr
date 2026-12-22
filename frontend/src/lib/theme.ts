import type { Theme } from "./api";

/** The page colour of each theme, for the browser's own bar on phones. */
const PAGE: Record<Theme, string> = { dim: "#16181d", dark: "#0c0d10", black: "#000000" };
const KEY = "transarr.theme";

/** Kept in the browser too, so the right colours show before the settings have loaded. */
export function applyTheme(value: string | null | undefined) {
  const theme: Theme = value && value in PAGE ? (value as Theme) : "dim";
  document.documentElement.dataset.theme = theme;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", PAGE[theme]);
  try { localStorage.setItem(KEY, theme); } catch { /* private mode */ }
}
export function savedTheme() {
  try { return localStorage.getItem(KEY); } catch { return null; }
}
