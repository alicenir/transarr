export const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString("en")} ${n === 1 ? one : many}`;
export const count = (n: number) => n.toLocaleString("en");
/** "about $0.60", or "less than $0.01", which needs no "about". */
export const about = (n: number) => (n > 0 && n < 0.01 ? money(n) : `about ${money(n)}`);
export const upper = (t: string) => t[0].toUpperCase() + t.slice(1);
export const money = (n: number) => (n > 0 && n < 0.01 ? "less than $0.01" : `$${n.toFixed(2)}`);
/** The API stores UTC; SQLite drops the offset. */
export const when = (iso: string) => new Date(/[Z+]|-\d\d:\d\d$/.test(iso.slice(10)) ? iso : `${iso}Z`);

export function ago(iso: string | null): string {
  if (!iso) return "never";
  const s = Math.round((when(iso).getTime() - Date.now()) / 1000);
  const rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
  const a = Math.abs(s);
  if (a < 45) return s > 0 ? "in a moment" : "just now";
  if (a < 3600) return rtf.format(Math.round(s / 60), "minute");
  if (a < 86400) return rtf.format(Math.round(s / 3600), "hour");
  return rtf.format(Math.round(s / 86400), "day");
}
/** Today 14:31, Yesterday 02:00, 18 Dec 09:12 */
export function moment(iso: string) {
  const d = when(iso);
  const time = d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  const days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 86400000);
  return days === 0 ? `Today ${time}` : days === 1 ? `Yesterday ${time}` : `${d.toLocaleDateString("en-GB", { day: "numeric", month: "short" })} ${time}`;
}
export function duration(seconds: number) {
  const m = Math.round(seconds / 60);
  if (m < 1) return "a minute";
  if (m < 90) return plural(m, "minute");
  const h = m / 60;
  return h < 48 ? `${h < 10 ? h.toFixed(1).replace(".0", "") : Math.round(h)} hours` : plural(Math.round(h / 24), "day");
}
export function clock(ms: number) {
  const s = Math.floor(ms / 1000);
  const p = (n: number) => String(n).padStart(2, "0");
  const h = Math.floor(s / 3600);
  return `${h ? `${h}:${p(Math.floor(s / 60) % 60)}` : Math.floor(s / 60)}:${p(s % 60)}`;
}
/** Subtitle markup out, for reading and counting. */
export const bare = (t: string) => t.replace(/<\/?[ibu]>/gi, "");
export const lettersPerSecond = (text: string, startMs: number, endMs: number) =>
  Math.round(bare(text).replace(/\n/g, " ").trim().length / Math.max(0.3, (endMs - startMs) / 1000));

const REASONS: Record<string, string> = {
  missing_id: "The service skipped this line", empty: "Came back empty", wrong_script: "Not in the target language",
  untranslated: "Left untranslated", too_long: "Much longer than the original", too_short: "Much shorter than the original",
  service_error: "The service failed", bad_json: "Unreadable answer from the service", high_cps: "Too long to read in time",
  both_forms: "Has two forms instead of one", repeats: "Same text as the line next to it",
  long_lines: "Long lines", refused: "The service declined to translate this",
};
/** Why a line wants a look, in words. Among warnings only `unsure:` and reading speed count. */
export function why(flag: string | null, warnings: string | null): string {
  const w = (warnings ?? "").split("|");
  const unsure = w.find((x) => x.startsWith("unsure:"))?.slice(7).trim();
  const out = (flag ?? "").split(/[,;]\s*/).filter(Boolean)
    .map((x) => REASONS[x] ?? (x.startsWith("leak") ? "Contains untranslated words" : x.replaceAll("_", " ")));
  if (w.some((x) => x.startsWith("high_cps"))) out.push(REASONS.high_cps);
  if (unsure) out.push(unsure.charAt(0).toUpperCase() + unsure.slice(1));
  return out.join(", ");
}
