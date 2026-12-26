import { useState } from "react";
import { api, useApi, type MediaItem, type ModelChoice, type Req, type Settings } from "../lib/api";
import { about, clock, upper } from "../lib/format";
import { useLangs } from "../lib/langs";
import { useLive } from "../lib/live";
import { Link } from "../lib/router";
import type { Kind } from "./media";
import { Button, Icon, Labeled, Spinner, useAction } from "./ui";

/** Marks a feature that is still being tried out. */
export const Beta = () => <span className="inline-block rounded-chip bg-s3 px-2 py-0.5 align-middle text-sm font-semibold tracking-wide text-warn">BETA</span>;

const idOf = (r: Req, kind: Kind) => (kind === "movies" ? r.movie_id : r.episode_id);

/** Up to where it can be watched, in one sentence. */
function Ready({ r, minutes }: { r: Req; minutes: number }) {
  const { name } = useLangs();
  const lang = name(r.target_lang);
  if (r.status === "completed" || r.status === "needs_review")
    return <p className="flex gap-2.5"><Icon name="check" className="mt-0.5 shrink-0 text-ok" /><span>The whole {lang} subtitle is ready. Is the video on already? Stop and resume it to load the rest.</span></p>;
  if (!r.watch?.until) return <p className="flex gap-2.5"><Spinner /><span>{r.phase === "extracting" ? "Getting the subtitles out of the video. A big file can take a few minutes." : r.phase === "listening" ? "Listening to the sound first. This takes longer." : `Translating the first ${minutes} minutes${r.watch?.from ? `, from ${clock(r.watch.from)}` : ""}.`}</span></p>;
  return <p className="flex gap-2.5"><Icon name="check" className="mt-0.5 shrink-0 text-ok" /><span>You can watch from {clock(r.watch.from)} to {clock(r.watch.until)} now. Start the video, or stop and resume it, and choose {lang}. The rest is on its way, {r.progress}% is done.</span></p>;
}

/** The first part of a title is translated before the rest, so it can be watched soon. */
export function WatchNow({ kind, titles, settings }: { kind: Kind; titles: { item: MediaItem; label: string }[]; settings: Settings | null }) {
  const { name } = useLangs();
  const { busy, run } = useAction();
  const { data, reload } = useApi<Req[]>("/watch");
  const [live, setLive] = useState<Record<number, Req>>({});
  const [picked, setPicked] = useState<number | null>(null);
  const mine = (r: Req) => titles.some((t) => t.item.id === idOf(r, kind));
  useLive({
    // a finished one has no "watch" any more: only follow what this page saw being made
    "request.progress": (r: Req) => { if (mine(r)) setLive((l) => (r.watch || l[r.id] ? { ...l, [r.id]: { ...r, watch: r.watch ?? l[r.id]?.watch } } : l)); },
    reconnected: () => void reload(),
  });
  if (!settings || settings.watch_mode === "off") return null;
  const seen: Record<number, Req> = Object.fromEntries((data ?? []).filter(mine).map((r) => [r.id, r]));
  const shown = Object.values<Req>({ ...seen, ...live }).filter((r) => r.status !== "failed" && r.status !== "cancelled");
  const can = titles.filter(({ item }) => item.source && !item.file_missing && !shown.some((r) => idOf(r, kind) === item.id) && Object.values(item.targets).some((t) => t.state === "missing" && t.request?.status !== "in_progress"));
  if (!can.length && !shown.length) return null;
  const now = can.find((t) => t.item.id === picked) ?? can[0];
  const target = now && Object.entries(now.item.targets).find(([, t]) => t.state === "missing")?.[0];
  return (
    <section className="card grid gap-4">
      <div>
        <h2>Watch now <Beta /></h2>
        {now && <p className="mt-1.5 max-w-[65ch] text-mute">Translates the first {settings.watch_minutes} minutes before the rest, so you can start soon. If it&apos;s already on in Plex, Jellyfin or Emby, it begins at that minute.</p>}
      </div>
      {shown.map((r) => <div key={r.id} aria-live="polite" className="rounded-ctl bg-s2 p-4">{titles.length > 1 && <h3 className="mb-1.5 font-semibold">{titles.find((t) => t.item.id === idOf(r, kind))?.label}</h3>}<Ready r={r} minutes={settings.watch_minutes} /></div>)}
      {now && target && (
        <div className="flex flex-wrap items-end gap-3">
          {titles.length > 1 && <div className="min-w-0 flex-1 basis-60"><Labeled label="Episode">{(id) => <select id={id} className="field" value={now.item.id} onChange={(e) => setPicked(Number(e.target.value))}>{can.map((t) => <option key={t.item.id} value={t.item.id}>{t.label}</option>)}</select>}</Labeled></div>}
          <Button busy={busy === "watch"} onClick={() => run("watch", async () => { await api.post("/watch", kind === "movies" ? { movie_id: now.item.id } : { episode_id: now.item.id }); await reload(); })}>Watch in {name(target)}</Button>
          <Price kind={kind} item={now.item} />
        </div>
      )}
      <p className="text-sm text-mute">Players read a subtitle when the video starts. Lines that aren&apos;t ready yet show in the original language. <Link href="/settings/automation" className="underline">Settings</Link></p>
    </section>
  );
}

function Price({ kind, item }: { kind: Kind; item: MediaItem }) {
  const { data } = useApi<ModelChoice[]>(`/${kind}/${item.id}/models?source_path=${encodeURIComponent(item.source!.path)}`);
  const usual = data?.find((m) => m.usual);
  return usual && usual.cost_usd !== null ? <p className="flex items-center text-sm text-mute sm:min-h-12">{upper(about(usual.cost_usd))} for the whole title</p> : null;
}
