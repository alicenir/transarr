export const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString("en")} ${n === 1 ? one : many}`;
export const money = (n: number) => (n > 0 && n < 0.01 ? "<$0.01" : `$${n.toFixed(2)}`);
export function ago(iso: string | null): string {
  if (!iso) return "never";
  // the API stores UTC; SQLite drops the offset
  const t = new Date(/[Z+]|-\d\d:\d\d$/.test(iso.slice(10)) ? iso : `${iso}Z`).getTime();
  const s = Math.round((t - Date.now()) / 1000);
  const rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
  const a = Math.abs(s);
  if (a < 45) return s > 0 ? "in a moment" : "just now";
  if (a < 3600) return rtf.format(Math.round(s / 60), "minute");
  if (a < 86400) return rtf.format(Math.round(s / 3600), "hour");
  return rtf.format(Math.round(s / 86400), "day");
}
export function clock(ms: number) {
  const s = Math.floor(ms / 1000);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${Math.floor(s / 3600)}:${p(Math.floor(s / 60) % 60)}:${p(s % 60)}`;
}
export const code = (c: string | null) => (c ? c.toUpperCase() : "?");
const REASONS: Record<string, string> = {
  missing_id: "the service skipped this line", empty: "came back empty", wrong_script: "not in the target language",
  untranslated: "left untranslated", too_long: "much longer than the source", too_short: "much shorter than the source",
  service_error: "the service failed", bad_json: "unreadable answer from the service", high_cps: "fast to read", long_lines: "long lines",
};
export const reason = (r: string | null) =>
  (r ?? "").split(/[,;]\s*/).filter(Boolean).map((x) => REASONS[x] ?? (x.startsWith("leak") ? "contains untranslated words" : x.replaceAll("_", " "))).join(", ");
