import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { useApi, type Dashboard, type Coverage } from "../lib/api";
import { count, duration, money, plural } from "../lib/format";
import { useLangs, useTarget } from "../lib/langs";
import { useDebounced, useLive } from "../lib/live";
import { Link, setQuery, useLocation } from "../lib/router";
import { Chips, Empty, LinkButton, Loading, PageHead, Problem } from "../components/ui";
import { Poster } from "../components/media";
import { TasksTabs } from "./Tasks";

const PERIODS = [["7", "7 days"], ["30", "30 days"], ["90", "90 days"], ["365", "Year"], ["0", "All time"]] as const;
type Period = (typeof PERIODS)[number][0];
type Metric = "titles" | "lines" | "cost_usd";

/** 12,900 → 12.9K; small numbers in full. */
const compact = (n: number) => (n >= 10_000 ? new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(n) : count(Math.round(n)));
const pct = (part: number, whole: number) => (whole ? Math.round((part / whole) * 100) : 0);
/** A share, with one decimal below 10% so a few lines don't read as none. */
const share = (part: number, whole: number) => {
  if (!whole || !part) return "0%";
  const p = (part / whole) * 100;
  return p < 0.1 ? "under 0.1%" : p < 10 ? `${p.toFixed(1).replace(/\.0$/, "")}%` : `${Math.round(p)}%`;
};
const dollars = (n: number) => (n >= 100 ? `$${Math.round(n).toLocaleString("en")}` : money(n));
const fmt = (m: Metric, v: number) => (m === "cost_usd" ? dollars(v) : compact(v));
const dayName = (iso: string, unit: string, long = false) => {
  const d = new Date(`${iso}T00:00:00`);
  if (unit === "month") return d.toLocaleDateString("en", { month: long ? "long" : "short", year: "numeric" });
  const s = d.toLocaleDateString("en", { month: "short", day: "numeric" });
  return unit === "week" && long ? `Week of ${s}` : s;
};
const TRIGGERS: Record<string, string> = { manual: "You, one title at a time", bulk: "You, in a bulk translation", automation: "Automatic translation", webhook: "A new download", schedule: "A schedule", api: "Another app" };

export function StatsPage() {
  const { query } = useLocation();
  const days = (PERIODS.some(([v]) => v === query.get("days")) ? query.get("days") : "30") as Period;
  const { data, error, loading, reload } = useApi<Dashboard>(`/dashboard?days=${days}`);
  const { name, wanted } = useTarget();
  const soon = useDebounced(() => void reload(), 1500);
  useLive({ "request.progress": (r) => { if (r.status !== "in_progress") soon(); }, "library.changed": soon, reconnected: soon });

  if (error && !data) return <><PageHead title="Stats" /><Problem message={error} retry={reload} /></>;
  if (!data) return <><PageHead title="Stats" /><Loading /></>;
  const { movies, episodes } = data.coverage;
  const total = movies.total + episodes.total;
  const have = movies.ours + movies.theirs + episodes.ours + episodes.theirs;
  const ours = movies.ours + episodes.ours;
  const period = PERIODS.find(([v]) => v === days)![1];
  const span = days === "0" ? "since you started" : `in the last ${days === "365" ? "year" : period.toLowerCase()}`;
  const since = `Since ${new Date(`${data.start}T00:00:00`).toLocaleDateString("en", { month: "long", day: "numeric", year: "numeric" })}`;
  return (
    <>
      <PageHead
        title={total ? `${name} for ${count(have)} of ${plural(total, "title")}` : "Stats"}
        sub={total ? <>{count(ours)} written by TransArr, {count(have - ours)} downloaded or made by someone else.{" "}
          {movies.missing + episodes.missing ? `${count(movies.missing + episodes.missing)} still ${movies.missing + episodes.missing === 1 ? "needs" : "need"} ${wanted}.` : ""}</> : "Sync your library to see how much of it has a subtitle."}
      />
      <div className="mt-6 md:hidden"><TasksTabs here="stats" /></div>
      <div className="mt-7 flex flex-wrap items-center gap-3">
        <Chips<Period> label="Period" value={days} onChange={(v) => setQuery({ days: v === "30" ? null : v })} options={PERIODS.map(([value, label]) => ({ value, label }))} />
      </div>
      <div className={`mt-6 grid grid-cols-1 gap-5 transition-opacity lg:grid-cols-12 ${loading ? "opacity-60" : ""}`}>
        <section className="card lg:col-span-5" aria-labelledby="cov">
          <h2 id="cov">Your library now</h2>
          <div className="mt-5 flex items-end gap-4">
            <div className="text-[56px] leading-none font-semibold tracking-tight">{pct(have, total)}%</div>
            <p className="pb-1.5 text-mute">of movies and episodes have {wanted}</p>
          </div>
          <div className="mt-7 grid gap-6">
            <CoverageRow label="Movies" c={movies} />
            <CoverageRow label="Episodes" c={episodes} />
          </div>
          <Legend items={[["bg-viz-1", "Written by TransArr"], ["bg-viz-2", "Downloaded"], ["bg-s4", `Needs ${wanted}`], ["bg-s3 edge", "Nothing to translate from"]]} />
        </section>

        <section className="grid grid-cols-2 gap-3 sm:gap-5 lg:col-span-7" aria-label={`Translated ${span}`}>
          <Tile label="Titles translated" value={compact(data.totals.titles)} was={data.previous ? `${count(data.previous.titles)} the ${period.toLowerCase()} before` : since} />
          <Tile label="Lines translated" value={compact(data.totals.lines)} was={data.previous ? `${compact(data.previous.lines)} the ${period.toLowerCase()} before` : `${compact(data.totals.characters)} characters`} />
          <Tile label="Spent" value={dollars(data.totals.cost_usd)} was={data.previous ? `${dollars(data.previous.cost_usd)} the ${period.toLowerCase()} before` : since} />
          <Tile label="For each title" value={data.totals.titles ? dollars(data.totals.cost_usd / data.totals.titles) : "–"}
            was={data.totals.lines ? `${dollars((data.totals.cost_usd / data.totals.lines) * 1000)} per 1,000 lines` : "Nothing translated yet"} />
        </section>

        <Activity data={data} span={span} />





        <div className="grid min-w-0 grid-cols-1 content-start gap-5 lg:col-span-7">
          <section className="card" aria-labelledby="models">
            <h2 id="models">Models</h2>
            <p className="mt-1 text-mute">Titles each one translated {span}.</p>
            {data.models.length ? <Models models={data.models} /> : <p className="mt-6 text-mute">Nothing translated {span}.</p>}
          </section>
          <section className="card" aria-labelledby="langs">
            <h2 id="langs">Subtitles in your library</h2>
            <p className="mt-1 text-mute">Text subtitles by language, as files and tracks inside videos.</p>
            <Languages rows={data.languages} />
          </section>
        </div>
        <div className="grid min-w-0 grid-cols-1 content-start gap-5 lg:col-span-5">
          <section className="card" aria-labelledby="quality">
            <h2 id="quality">How it went</h2>
            <dl className="mt-4 divide-y divide-line">
              <Fact term="Lines to check now" value={count(data.to_check.lines)}
                note={data.to_check.titles ? <>In {plural(data.to_check.titles, "title")}. <Link href="/queue" className="text-accent hover:underline">Open the queue</Link></> : "Nothing is waiting for you."} />
              <Fact term="Needed a look" value={share(data.quality.flagged, data.quality.lines)} note={`${compact(data.quality.flagged)} of ${compact(data.quality.lines)} lines ${span}`} />
              <Fact term="Lines you edited" value={count(data.quality.edited)} note={`In titles finished ${span}`} />
              <Fact term="Reused for free" value={compact(data.quality.reused)} note="Lines translated before, taken from the cache" />
              <Fact term="Timing corrected" value={count(data.quality.timed)} note={`${plural(data.quality.timed, "title")} matched to the sound before translating`} />
              <Fact term="Time per title" value={data.quality.titles && data.quality.seconds ? duration(data.quality.seconds / data.quality.titles) : "–"} note="From start to the saved file" />
            </dl>
          </section>
          <section className="card" aria-labelledby="who">
            <h2 id="who">Who started them</h2>
            <Started triggers={data.triggers} />
          </section>
        </div>

        {data.recent.length > 0 && (
          <section className="card lg:col-span-12" aria-labelledby="recent">
            <div className="flex flex-wrap items-baseline justify-between gap-3">
              <h2 id="recent">Recently translated</h2>
              <Link href="/queue" className="text-mute hover:text-text">All in the queue</Link>
            </div>
            <ul className="mt-5 grid grid-cols-3 gap-4 sm:grid-cols-4 md:grid-cols-6 xl:grid-cols-12">
              {data.recent.map((r) => (
                <li key={r.id} className="min-w-0">
                  <Link href={r.status === "needs_review" ? `/check/${r.id}` : r.movie_id ? `/movie/${r.movie_id}` : r.show_id ? `/show/${r.show_id}` : `/check/${r.id}`} className="group block">
                    <span className="lift block aspect-[2/3] overflow-hidden rounded-ctl edge"><Poster url={r.poster_url} title={r.title} /></span>
                    <span className="mt-2 block truncate text-sm font-medium group-hover:text-accent">{r.title}</span>
                    <span className="block truncate text-sm text-mute">{r.flagged ? `${r.flagged} to check` : `${compact(r.lines)} lines`}</span>
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </>
  );
}

// ---------------------------------------------------------------- figures
function Tile({ label, value, was }: { label: string; value: string; was: string }) {
  return (
    <div className="card flex flex-col justify-between gap-3">
      <div className="text-mute">{label}</div>
      <div className="text-[32px] leading-none font-semibold tracking-tight sm:text-[40px]">{value}</div>
      <div className="text-sm text-mute">{was}</div>
    </div>
  );
}

function Fact({ term, value, note }: { term: string; value: string; note: ReactNode }) {
  return (
    <div className="flex items-baseline gap-4 py-3.5">
      <div className="min-w-0 flex-1">
        <dt className="font-medium">{term}</dt>
        <dd className="mt-0.5 text-sm text-mute">{note}</dd>
      </div>
      <dd className="num text-xl font-semibold">{value}</dd>
    </div>
  );
}

function Legend({ items }: { items: [string, string][] }) {
  return (
    <ul className="mt-6 flex flex-wrap gap-x-5 gap-y-2 text-sm text-soft">
      {items.map(([tone, label]) => <li key={label} className="flex items-center gap-2"><span aria-hidden className={`h-3 w-3 rounded-[4px] ${tone}`} />{label}</li>)}
    </ul>
  );
}

/** One whole split into parts: a tall segmented bar with the share printed where it fits. */
function CoverageRow({ label, c }: { label: string; c: Coverage }) {
  const parts: [string, number, string, string][] = [
    ["Written by TransArr", c.ours, "bg-viz-1", "text-ink"],
    ["Downloaded", c.theirs, "bg-viz-2", "text-ink"],
    ["Needs a subtitle", c.missing, "bg-s4", "text-text"],
    ["Nothing to translate from", c.cant, "bg-s3", "text-soft"],
  ];
  const named = parts.filter(([, n]) => n).map(([l, n]) => `${l} ${count(n)}`).join(", ");
  const [bar, width] = useWidth();
  return (
    <div>
      <div className="mb-2 flex items-baseline justify-between gap-3">
        <span className="font-medium">{label}</span>
        <span className="num text-sm text-mute">{c.total ? `${count(c.ours + c.theirs)} of ${count(c.total)}` : "None yet"}</span>
      </div>
      <div ref={bar} role="img" aria-label={`${label}: ${named || "none"}`} className="flex h-7 gap-0.5 overflow-hidden">
        {c.total === 0 && <div className="h-full flex-1 rounded-[4px] bg-s2" />}
        {parts.map(([l, n, bg, fg]) => n > 0 && (
          <div key={l} title={`${l}: ${count(n)} (${pct(n, c.total)}%)`} className={`flex h-full min-w-1 items-center rounded-[4px] px-2 text-sm font-semibold ${bg} ${fg}`} style={{ flexGrow: n, flexBasis: 0 }}>
            <span className="num overflow-visible whitespace-nowrap">{(n / c.total) * width >= 52 ? `${pct(n, c.total)}%` : ""}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
/** The width of an element, kept up to date. */
function useWidth(): [RefObject<HTMLDivElement | null>, number] {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    setW(el.clientWidth);
    const ro = new ResizeObserver(([e]) => setW(Math.round(e.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

// ---------------------------------------------------------------- activity chart
function Activity({ data, span }: { data: Dashboard; span: string }) {
  const [metric, setMetric] = useState<Metric>("titles");
  const [table, setTable] = useState(false);
  const [hover, setHover] = useState<number | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(0);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    setW(el.clientWidth);
    const ro = new ResizeObserver(([e]) => setW(Math.round(e.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, [table]);
  useEffect(() => setHover(null), [data, metric]);

  const s = data.series;
  const per = data.unit === "day" ? "day" : data.unit;
  const values = s.map((p) => p[metric]);
  const max = niceMax(Math.max(0, ...values));
  const active = values.filter((v) => v > 0);
  const avg = active.length ? values.reduce((a, b) => a + b, 0) / values.length : 0;
  const H = 240, top = 18, bottom = 28, left = 44, right = 8;
  const plotW = Math.max(40, w - left - right), plotH = H - top - bottom;
  const slot = plotW / Math.max(1, s.length);
  const barW = Math.max(2, Math.min(24, slot - 2));
  const y = (v: number) => top + plotH - (max ? (v / max) * plotH : 0);
  const ticks = [0, max / 2, max];
  const every = Math.max(1, Math.ceil(s.length / Math.max(2, Math.floor(plotW / 90))));
  const tip = hover !== null ? s[hover] : null;

  return (
    <section className="card lg:col-span-12" aria-labelledby="act">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="act">Translated per {per}</h2>
          <p className="mt-1 text-mute">{active.length ? `On average ${fmt(metric, avg)} a ${per} ${span}.` : `Nothing translated ${span}.`}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Chips<Metric> label="Show" value={metric} onChange={setMetric} options={[{ value: "titles", label: "Titles" }, { value: "lines", label: "Lines" }, { value: "cost_usd", label: "Cost" }]} />
          <button type="button" aria-pressed={table} onClick={() => setTable(!table)} className="press min-h-12 rounded-ctl px-4 text-mute hover:bg-s2 hover:text-text">{table ? "Chart" : "Table"}</button>
        </div>
      </div>
      {table ? (
        <div className="mt-5 max-h-96 overflow-auto rounded-ctl edge">
          <table className="w-full text-left">
            <thead className="sticky top-0 bg-s2 text-sm text-mute"><tr><th className="px-4 py-2.5 font-medium">{per[0].toUpperCase() + per.slice(1)}</th><th className="px-4 py-2.5 text-right font-medium">Titles</th><th className="px-4 py-2.5 text-right font-medium">Lines</th><th className="px-4 py-2.5 text-right font-medium">Cost</th></tr></thead>
            <tbody className="num divide-y divide-line">
              {[...s].reverse().map((p) => <tr key={p.date}><td className="px-4 py-2">{dayName(p.date, data.unit, true)}</td><td className="px-4 py-2 text-right tabular-nums">{count(p.titles)}</td><td className="px-4 py-2 text-right tabular-nums">{count(p.lines)}</td><td className="px-4 py-2 text-right tabular-nums">{dollars(p.cost_usd)}</td></tr>)}
            </tbody>
          </table>
        </div>
      ) : (
        <div ref={box} className="relative mt-5" onPointerLeave={() => setHover(null)}>
          {w > 0 && <svg width={w} height={H} role="img" aria-label={`${metric === "cost_usd" ? "Cost" : metric === "lines" ? "Lines" : "Titles"} translated per ${per}, ${span}. Highest ${fmt(metric, Math.max(0, ...values))}. Use Table for every value.`} className="block">
            {ticks.map((t) => (
              <g key={t}>
                <line x1={left} x2={w - right} y1={y(t)} y2={y(t)} stroke="var(--color-line)" strokeWidth={1} />
                <text x={left - 10} y={y(t)} dy="0.32em" textAnchor="end" className="num fill-mute text-[13px]">{fmt(metric, t)}</text>
              </g>
            ))}
            {s.map((p, i) => {
              const v = p[metric];
              const x = left + i * slot + (slot - barW) / 2;
              const h = Math.max(0, y(0) - y(v));
              const r = Math.min(4, barW / 2, h);
              return (
                <g key={p.date}>
                  {v > 0 && <path d={roundTop(x, y(v), barW, h, r)} className={hover === i ? "fill-accent" : "fill-viz-1"} />}
                  {i % every === 0 && <text x={x + barW / 2} y={H - 6} textAnchor="middle" className="fill-mute text-[13px]">{dayName(p.date, data.unit)}</text>}
                  <rect x={left + i * slot} y={top} width={slot} height={plotH} fill="transparent" onPointerEnter={() => setHover(i)} onPointerDown={() => setHover(i)} />
                </g>
              );
            })}
            {avg > 0 && (
              <g pointerEvents="none">
                <line x1={left} x2={w - right} y1={y(avg)} y2={y(avg)} stroke="var(--color-soft)" strokeWidth={1.5} strokeDasharray="6 4" />
                <text x={w - right} y={y(avg) - 7} textAnchor="end" className="fill-soft text-[13px]">Average {fmt(metric, avg)}</text>
              </g>
            )}
          </svg>}
          {tip && hover !== null && (
            <div role="status" className="pointer-events-none absolute top-0 z-10 w-max min-w-40 rounded-ctl bg-s3 px-3.5 py-2.5 shadow-xl edge"
              style={{ left: Math.min(Math.max(0, left + hover * slot + slot / 2 - 80), Math.max(0, w - 170)) }}>
              <div className="text-sm text-mute">{dayName(tip.date, data.unit, true)}</div>
              <div className="num mt-1 text-lg font-semibold">{fmt(metric, tip[metric])} <span className="text-sm font-normal text-mute">{metric === "cost_usd" ? "spent" : metric}</span></div>
              <div className="num text-sm text-soft">{[metric !== "titles" && plural(tip.titles, "title"), metric !== "lines" && `${compact(tip.lines)} lines`, metric !== "cost_usd" && dollars(tip.cost_usd)].filter(Boolean).join(" · ")}</div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

/** A bar with 4px rounded data end and a square foot on the baseline. */
function roundTop(x: number, y: number, w: number, h: number, r: number) {
  if (h <= 0) return "";
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}
function niceMax(v: number) {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  const n = [1, 2, 2.5, 4, 5, 10].find((m) => m * p >= v)! * p;
  return v < 2 ? Math.max(2, Math.ceil(v)) : n;
}

// ---------------------------------------------------------------- lists
function Models({ models }: { models: Dashboard["models"] }) {
  const top = Math.max(...models.map((m) => m.titles), 1);
  return (
    <ul className="mt-5 grid gap-5">
      {models.map((m) => (
        <li key={m.model}>
          <div className="flex items-baseline justify-between gap-3">
            <span className="min-w-0 truncate font-medium">{m.model || "Model not recorded"}</span>
            <span className="num font-semibold">{plural(m.titles, "title")}</span>
          </div>
          <div className="mt-2 h-2 rounded-full bg-s2"><div className="h-full rounded-full bg-viz-1" style={{ width: `${(m.titles / top) * 100}%` }} /></div>
          <div className="num mt-2 text-sm text-mute">
            {[`${compact(m.lines)} lines`, dollars(m.cost_usd), m.titles && `${dollars(m.cost_usd / m.titles)} a title`, m.lines && `${share(m.flagged, m.lines)} to check`, m.titles && m.seconds && `${duration(m.seconds / m.titles)} each`].filter(Boolean).join(" · ")}
          </div>
        </li>
      ))}
    </ul>
  );
}

function Started({ triggers }: { triggers: Record<string, number> }) {
  const rows = Object.entries(triggers).filter(([, n]) => n > 0).sort((a, b) => b[1] - a[1]);
  const total = rows.reduce((a, [, n]) => a + n, 0);
  if (!total) return <p className="mt-4 text-mute">Nothing translated in this period.</p>;
  const tones = ["bg-viz-1", "bg-viz-2", "bg-s4", "bg-soft", "bg-mute", "bg-s3"];
  return (
    <>
      <div role="img" aria-label={rows.map(([t, n]) => `${TRIGGERS[t] ?? t} ${n}`).join(", ")} className="mt-5 flex h-2 gap-0.5">
        {rows.map(([t, n], i) => <div key={t} className={`h-full rounded-full ${tones[i % tones.length]}`} style={{ flexGrow: n, flexBasis: 0 }} />)}
      </div>
      <ul className="mt-4 divide-y divide-line">
        {rows.map(([t, n], i) => (
          <li key={t} className="flex items-center gap-3 py-2.5">
            <span aria-hidden className={`h-3 w-3 shrink-0 rounded-[4px] ${tones[i % tones.length]}`} />
            <span className="min-w-0 flex-1">{TRIGGERS[t] ?? t}</span>
            <span className="num font-semibold">{count(n)}</span>
            <span className="num w-12 text-right text-sm text-mute">{pct(n, total)}%</span>
          </li>
        ))}
      </ul>
    </>
  );
}

function Languages({ rows }: { rows: Dashboard["languages"] }) {
  const { name } = useLangs();
  const [all, setAll] = useState(false);
  const shown = useMemo(() => (all ? rows : rows.slice(0, 8)), [rows, all]);
  if (!rows.length) return <Empty title="No subtitles found yet" action={<LinkButton href="/tasks">Sync your library</LinkButton>} />;
  const top = rows[0].files;
  return (
    <>
      <ul className="mt-5 grid gap-3.5">
        {shown.map((r) => (
          <li key={r.lang} className="grid grid-cols-[minmax(6rem,9rem)_1fr_auto] items-center gap-3">
            <span className="truncate">{name(r.lang)}</span>
            <div className="h-2 rounded-full bg-s2"><div className="h-full rounded-full bg-viz-1" style={{ width: `${(r.files / top) * 100}%` }} /></div>
            <span className="num min-w-16 text-right font-semibold" title={r.ours ? `${count(r.ours)} written by TransArr` : undefined}>{count(r.files)}</span>
          </li>
        ))}
      </ul>
      {rows.length > 8 && <button type="button" onClick={() => setAll(!all)} className="press mt-4 min-h-12 rounded-ctl px-4 text-mute hover:bg-s2 hover:text-text">{all ? "Show fewer" : `Show all ${rows.length} languages`}</button>}
      {rows.some((r) => r.ours) && <p className="mt-3 text-sm text-mute">Of these, {count(rows.reduce((a, r) => a + r.ours, 0))} were written by TransArr.</p>}
    </>
  );
}
