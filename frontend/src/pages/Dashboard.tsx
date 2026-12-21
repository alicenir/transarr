import { useMemo, useState } from "react";
import { StatusText } from "../components/media";
import { Icon, LinkButton, Loading, PageHead, Problem } from "../components/ui";
import { useApi, type Stats, type Status } from "../lib/api";
import { ago, money, plural } from "../lib/format";
import { useLangs } from "../lib/langs";
import { useDebounced, useLive } from "../lib/live";
import { Link } from "../lib/router";

const DAYS = 30;
const dayLabel = (d: string) => new Date(`${d}T12:00:00`).toLocaleDateString("en", { day: "numeric", month: "short" });

/** One bar per day, one series, so one hue and no legend. Every value is also in the table below it. */
function Activity({ daily }: { daily: Stats["daily"] }) {
  const [hover, setHover] = useState<number | null>(null);
  const days = useMemo(() => {
    const by = new Map(daily.map((d) => [d.date, d]));
    return Array.from({ length: DAYS }, (_, i) => {
      const t = new Date();
      t.setHours(12, 0, 0, 0);
      t.setDate(t.getDate() - (DAYS - 1 - i));
      const date = `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, "0")}-${String(t.getDate()).padStart(2, "0")}`;
      return by.get(date) ?? { date, files: 0, lines: 0, cost_usd: 0 };
    });
  }, [daily]);
  const max = Math.max(...days.map((d) => d.files));
  const tip = hover === null ? null : days[hover];
  const move = (by: number) => setHover((h) => Math.max(0, Math.min(DAYS - 1, (h ?? DAYS - 1) + by)));
  return (
    <figure>
      <div className="flex gap-3">
        <div className="num flex w-6 flex-col justify-between text-right text-sm text-mute" aria-hidden><span className="-mt-2.5">{max}</span><span className="-mb-2.5">0</span></div>
        <div className="relative h-36 flex-1 outline-offset-4" tabIndex={0} role="img" aria-label={`Files translated per day over the last ${DAYS} days, highest ${max}. Use the arrow keys to read each day.`}
          onKeyDown={(e) => { if (e.key === "ArrowLeft") move(-1); if (e.key === "ArrowRight") move(1); if (e.key === "Escape") setHover(null); }}
          onPointerLeave={() => setHover(null)} onBlur={() => setHover(null)}>
          <span className="absolute inset-x-0 top-0 h-px bg-s3" aria-hidden />
          <span className="absolute inset-x-0 bottom-0 h-px bg-s3" aria-hidden />
          <div className="flex h-full">
            {days.map((d, i) => (
              <div key={d.date} className="flex h-full flex-1 items-end justify-center px-px" onPointerEnter={() => setHover(i)}>
                {d.files > 0 && <span className={`w-full max-w-4 rounded-t bg-accent ${hover !== null && hover !== i ? "opacity-45" : ""}`} style={{ height: `${(100 * d.files) / max}%`, minHeight: 3 }} />}
              </div>
            ))}
          </div>
          {tip && (
            <div aria-live="polite" className="pointer-events-none absolute bottom-full z-10 mb-2 rounded-lg bg-s3 px-3 py-2 text-sm whitespace-nowrap shadow-lg shadow-black"
              style={{ left: `${(100 * (hover! + 0.5)) / DAYS}%`, transform: `translateX(-${(100 * hover!) / (DAYS - 1)}%)` }}>
              <span className="font-semibold">{plural(tip.files, "file")}</span>
              <span className="block text-mute">{dayLabel(tip.date)}{tip.lines > 0 && `, ${plural(tip.lines, "line")}`}{tip.cost_usd > 0 && `, ${money(tip.cost_usd)}`}</span>
            </div>
          )}
        </div>
      </div>
      <div className="mt-2 ml-9 flex justify-between text-sm text-mute" aria-hidden><span>{dayLabel(days[0].date)}</span><span>Today</span></div>
      <details className="mt-2">
        <summary className="inline-flex min-h-11 items-center text-sm text-mute hover:text-text">Show as a table</summary>
        <table className="num w-full max-w-md text-sm">
          <thead className="text-left text-mute"><tr><th className="py-1 font-normal">Day</th><th className="font-normal">Files</th><th className="font-normal">Lines</th><th className="font-normal">Cost</th></tr></thead>
          <tbody>{days.filter((d) => d.files || d.lines).reverse().map((d) => <tr key={d.date}><td className="py-1">{dayLabel(d.date)}</td><td>{d.files}</td><td>{d.lines.toLocaleString("en")}</td><td>{money(d.cost_usd)}</td></tr>)}</tbody>
        </table>
      </details>
    </figure>
  );
}

function Gap({ href, count, total, kind, what }: { href: string; count: number; total: number; kind: string; what: string }) {
  return (
    <Link href={href} className="group flex min-h-24 items-center gap-4 rounded-2xl bg-s1 p-5 hover:bg-s2">
      <span className="min-w-0 flex-1">
        <span className="num block text-2xl font-bold">{total ? (count ? `${plural(count, kind)} without ${what}` : `Every ${kind} has ${what}`) : `No ${kind}s yet`}</span>
        {total > 0 && <span className="num text-mute">{count ? `of ${total.toLocaleString("en")} in your library` : `${plural(total, kind)} in your library`}</span>}
      </span>
      <Icon name="next" className="text-mute" />
    </Link>
  );
}

function Todo({ text, href, action }: { text: string; href: string; action: string }) {
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-2xl bg-s1 p-3 pl-5">
      <Icon name="warn" className="text-warn" />
      <span className="min-w-0 flex-1 basis-48">{text}</span>
      <LinkButton href={href}>{action}</LinkButton>
    </div>
  );
}

export function Dashboard() {
  const { data, error, reload } = useApi<Stats>(`/stats?days=${DAYS}`);
  const { data: st } = useApi<Status>("/status");
  const { name } = useLangs();
  const soon = useDebounced(reload, 1500);
  useLive({ "request.progress": (r) => { if (r.status !== "in_progress") soon(); }, "request.created": soon, "request.deleted": soon, "library.changed": soon, reconnected: soon });
  if (error) return <><PageHead title="Dashboard" /><Problem message={error} retry={reload} /></>;
  if (!data) return <Loading />;
  const targets = st?.target_languages ?? [];
  const what = targets.length === 1 ? `${name(targets[0])} subtitles` : "all subtitles";
  const l = data.library, review = data.by_status.needs_review ?? 0, t = data.totals;
  return (
    <>
      <PageHead title="Dashboard" />
      <div className="grid gap-4">
        {st && !st.radarr && !st.sonarr && <Todo text="Connect Radarr or Sonarr to load your library." href="/settings/connections" action="Connect" />}
        {st && !st.services && <Todo text="Add a translation service to start translating." href="/settings/services" action="Add a service" />}
        {st && !st.media_dir_exists && <Todo text={`The media folder ${st.media_dir} can't be found.`} href="/settings/system" action="Details" />}
        {l.files_not_found > 0 && <Todo text={`${plural(l.files_not_found, "file")} from Radarr or Sonarr can't be found on disk.`} href="/settings/connections" action="Check path mapping" />}
        {review > 0 && <Todo text={`${plural(review, "translation")} ${review === 1 ? "has" : "have"} lines worth checking.`} href="/translations?status=needs_review" action="Review" />}
        <div className="grid gap-4 md:grid-cols-2">
          <Gap href="/movies?filter=missing" count={l.movies_missing} total={l.movies} kind="movie" what={what} />
          <Gap href="/shows?filter=missing" count={l.episodes_missing} total={l.episodes} kind="episode" what={what} />
        </div>
        <section className="rounded-2xl bg-s1 p-5">
          <h2 className="text-lg font-semibold">Files translated per day</h2>
          <p className="num mb-7 text-mute">{t.files ? `${plural(t.files, "file")} and ${plural(t.lines, "line")} so far${t.cost_usd ? `, about ${money(t.cost_usd)}` : ""}` : "Nothing translated yet."}</p>
          {data.daily.some((d) => d.files) && <Activity daily={data.daily} />}
        </section>
        {data.recent.length > 0 && (
          <section className="rounded-2xl bg-s1 p-2">
            <h2 className="px-3 py-2 text-lg font-semibold">Latest translations</h2>
            {data.recent.map((r) => (
              <Link key={r.id} href={`/translations/${r.id}`} className="flex min-h-14 flex-wrap items-center gap-x-4 rounded-xl px-3 py-1 hover:bg-s2">
                <span className="min-w-0 flex-1 basis-48 break-words">{r.title}</span>
                <StatusText status={r.status} progress={r.progress} />
                <span className="w-28 text-right text-sm text-mute">{ago(r.completed_at ?? r.created_at)}</span>
              </Link>
            ))}
          </section>
        )}
      </div>
    </>
  );
}
