import { memo, useCallback, useDeferredValue, useEffect, useMemo, useState } from "react";
import { Poster } from "../components/media";
import { Button, Chips, Empty, Icon, LinkButton, Loading, PageHead, Problem, SearchField, TONE, useAction, type Tone } from "../components/ui";
import { api, useApi, type Estimate, type ScopeBody, type Settings, type Wall, type WallItem } from "../lib/api";
import { count, duration, money, plural } from "../lib/format";
import { useTarget } from "../lib/langs";
import { useDebounced, useLive } from "../lib/live";
import { Link, setQuery, useLocation } from "../lib/router";
import { translate } from "../lib/scope";

type Filter = "all" | "need" | "check" | "ready";
const keyOf = (i: WallItem) => `${i.kind}:${i.id}`;
const canPick = (i: WallItem) => !!i.counts.need && i.include;

/** The one thing to say about a title. */
function say(i: WallItem, lang: string): [string, Tone | "plain"] {
  const n = i.counts;
  if (n.busy) return [i.progress ? `Translating, ${i.progress}%` : "In the queue", "accent"];
  if (n.need) return !i.include ? ["Left out", "mute"] : [i.kind === "show" ? `${plural(n.need, "episode")} ${n.need === 1 ? "needs" : "need"} ${lang}` : `Needs ${lang}`, "plain"];
  if (n.check) return [`${plural(i.check_lines, "line")} to check`, "warn"];
  if (n.wrong) return [`Labelled ${lang}, but isn't`, "bad"];
  if (n.none) return [i.kind === "show" && i.total > n.none ? `${plural(n.none, "episode")} without a subtitle` : "No subtitle to translate", "mute"];
  if (n.lost) return [i.kind === "show" ? `${plural(n.lost, "episode")} not found` : "Video not found", "bad"];
  if (n.ready) return [`${lang[0].toUpperCase()}${lang.slice(1)} ready`, "ok"];
  return [i.total ? "Left out" : "No episodes yet", "mute"];
}

const Tile = memo(function Tile({ item, picked, onPick, lang }: { item: WallItem; picked: boolean; onPick: (i: WallItem) => void; lang: string }) {
  const [text, tone] = say(item, lang);
  const href = `/${item.kind}/${item.id}`;
  const box = "relative block aspect-2/3 w-full overflow-hidden rounded-[18px] transition-shadow";
  const art = (
    <>
      <Poster url={item.poster_url} title={item.title} />
      {picked && <span className="absolute top-3 right-3 grid h-[34px] w-[34px] place-items-center rounded-full bg-accent text-deep"><Icon name="check" size={20} /></span>}
      {!!item.counts.busy && <span className="absolute inset-x-3 bottom-3 h-2 overflow-hidden rounded-full bg-black/70"><span className="grow block h-full bg-accent" style={{ width: `${item.progress ?? 0}%` }} /></span>}
    </>
  );
  return (
    <article className="flex min-w-0 flex-col gap-2.5">
      {canPick(item)
        ? <button type="button" aria-pressed={picked} aria-label={`${picked ? "Deselect" : "Select"} ${item.title}`} onClick={() => onPick(item)} className={`${box} ${picked ? "shadow-[0_0_0_4px_#000,0_0_0_8px_var(--color-accent)]" : ""}`}>{art}</button>
        : <Link href={item.check_id && !item.counts.busy ? `/check/${item.check_id}` : href} aria-label={item.title} className={box}>{art}</Link>}
      <div>
        <Link href={href} className="block py-0.5 text-[17px] leading-snug font-medium break-words hover:text-accent">{item.title}</Link>
        <span className={`text-[15px] ${tone === "plain" ? "" : TONE[tone]}`}>{text}</span>
      </div>
    </article>
  );
});

function PickBar({ picked, onClear }: { picked: WallItem[]; onClear: () => void }) {
  const scope: ScopeBody = useMemo(() => ({ movies: picked.filter((i) => i.kind === "movie").map((i) => i.id), shows: picked.filter((i) => i.kind === "show").map((i) => i.id) }), [picked]);
  const { data: settings } = useApi<Settings>("/settings");
  const [est, setEst] = useState<Estimate | null>(null);
  useEffect(() => {
    let live = true;
    const t = setTimeout(() => void api.post<Estimate>("/bulk/estimate", scope).then((e) => { if (live) setEst(e); }).catch(() => undefined), 250);
    return () => { live = false; clearTimeout(t); };
  }, [scope]);
  const titles = picked.reduce((a, i) => a + (i.counts.need ?? 0), 0);
  const p = est?.levels[settings?.context_level ?? "scene"];
  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-[calc(60px+env(safe-area-inset-bottom))] z-20 px-3 pb-3 md:bottom-0 md:pb-6">
      <div role="region" aria-label="Selection" className="rise pointer-events-auto mx-auto flex max-w-[1360px] flex-wrap items-center gap-x-7 gap-y-3 rounded-[22px] bg-s3 p-3 pl-5 shadow-[0_-20px_60px_#000] sm:p-4 sm:pl-6">
        <strong className="text-xl font-semibold">{count(titles)} selected</strong>
        <span className="num text-soft">{est && p && `${plural(est.lines, "line")}, ${p.cost_usd === null ? "" : `about ${money(p.cost_usd)} and `}${duration(p.seconds)}`}</span>
        <span className="flex w-full gap-3 sm:ml-auto sm:w-auto">
          <Button className="bg-s4!" onClick={onClear}>Clear</Button>
          <Button variant="primary" className="flex-1" onClick={() => translate(scope)}>Translate {count(titles)}</Button>
        </span>
      </div>
    </div>
  );
}

export function LibraryPage() {
  const { data, error, reload, setData } = useApi<Wall>("/library/wall");
  const { name, wanted: lang } = useTarget();
  const { query } = useLocation();
  const filter = (query.get("show") as Filter) ?? "all";
  const kind = query.get("kind") ?? "";
  const sort = query.get("sort") ?? "";
  const [q, setQ] = useState("");
  const words = useDeferredValue(q.trim().toLowerCase());
  const [sel, setSel] = useState<Set<string>>(new Set());
  const { busy, run } = useAction();
  const soon = useDebounced(reload, 1200);
  const [sync, setSync] = useState<Record<string, [number, number]>>({});
  useLive({
    "request.progress": (r) => {
      if (r.status !== "in_progress") return soon();
      if (r.movie_id) setData((d) => d && { ...d, items: d.items.map((i) => (i.kind === "movie" && i.id === r.movie_id ? { ...i, state: "busy", counts: { busy: 1 }, progress: r.progress } : i)) });
    },
    "request.created": soon, "request.deleted": soon, reconnected: soon,
    "library.changed": (e) => { setSync(({ [e.kind]: _, ...rest }) => rest); soon(); },
    "sync.progress": (e) => setSync((s) => ({ ...s, [e.kind]: [e.done, e.total] })),
    "task.state": (e) => { if (e.name.endsWith("_sync")) soon(); },
  });
  const onPick = useCallback((i: WallItem) => setSel((s) => { const n = new Set(s); if (!n.delete(keyOf(i))) n.add(keyOf(i)); return n; }), []);
  const items = data?.items ?? [];
  const picked = useMemo(() => items.filter((i) => sel.has(keyOf(i)) && canPick(i)), [items, sel]);
  const shown = useMemo(() => {
    const test: Record<Filter, (i: WallItem) => boolean> = { all: () => true, need: canPick, check: (i) => !!i.counts.check, ready: (i) => i.state === "ready" && !!i.counts.ready };
    const l = items.filter((i) => (test[filter] ?? test.all)(i) && (!kind || i.kind === kind) && (!words || i.title.toLowerCase().includes(words)));
    return sort === "new" ? [...l].sort((a, b) => (b.added_at ?? "").localeCompare(a.added_at ?? "")) : l;
  }, [items, filter, kind, words, sort]);

  if (error && !data) return <><PageHead title="Library" /><Problem message={error} retry={reload} /></>;
  if (!data) return <Loading />;
  const doSync = () => run("sync", async () => { await api.post("/library/sync"); await reload(); });
  const running = Object.values(sync);
  if (!items.length) {
    return (
      <>
        <PageHead title={data.syncing ? "Reading your library" : "Your library is empty"} />
        {data.syncing
          ? <Empty title="This takes a few minutes the first time" action={<Loading />}>{running.length ? `${count(running.reduce((a, [d]) => a + d, 0))} of ${count(running.reduce((a, [, t]) => a + t, 0))} titles checked for subtitles. Posters show up here as soon as it's done.` : "Titles come from Radarr and Sonarr. Posters show up here as soon as they are read."}</Empty>
          : data.connected
            ? <Empty title="No titles yet" action={<Button variant="primary" busy={busy === "sync"} onClick={doSync}>Sync now</Button>}>Radarr and Sonarr are connected. Sync to read your movies and shows from them.</Empty>
            : <Empty title="Connect Radarr or Sonarr" action={<LinkButton href="/settings/connections" variant="primary">Connect your library</LinkButton>}>TransArr reads your movies and shows from them, and saves new subtitles next to your videos.</Empty>}
      </>
    );
  }
  const need = data.need.movies + data.need.episodes;
  const parts = [data.need.movies && plural(data.need.movies, "movie"), data.need.episodes && plural(data.need.episodes, "episode")].filter(Boolean).join(" and ");
  const tally = (...states: (keyof WallItem["counts"])[]) => items.reduce((a, i) => a + (i.include ? states.reduce((n, s) => n + (i.counts[s] ?? 0), 0) : 0), 0);
  const busyNow = tally("busy"), stuck = tally("none", "wrong", "lost");
  // never claim more than is true: waiting titles and titles without a usable subtitle don't have the language yet
  const [title, sub] = need ? [`${plural(need, "title")} ${need === 1 ? "needs" : "need"} ${lang}`, `${parts}, out of ${count(data.total)} in your library`]
    : busyNow ? [`${plural(busyNow, "title")} on the way`, `Being translated or waiting in the queue, out of ${count(data.total)} in your library`]
      : stuck ? ["Nothing left to translate", `${plural(stuck, "title")} ${stuck === 1 ? "has" : "have"} no usable subtitle or video. The reason is under the poster.`]
        : [`Everything has ${lang}`, `${plural(data.total, "movie or episode", "movies and episodes")} in your library`];
  const nCheck = items.filter((i) => i.counts.check).length;
  return (
    <>
      <PageHead title={title} sub={sub}>
        {!need && busyNow > 0 && <LinkButton href="/queue">Open the queue</LinkButton>}
        {need > 0 && <>
          <Button onClick={() => { setSel(new Set(items.filter(canPick).map(keyOf))); setQuery({ show: "need" }); }}>Select all missing</Button>
          <Button variant="primary" onClick={() => translate({ all_missing: true })}>Translate all {count(need)}</Button>
        </>}
      </PageHead>
      <div className="flex flex-wrap items-center justify-between gap-4">
        <Chips<Filter> label="Show" value={filter} onChange={(v) => setQuery({ show: v === "all" ? null : v })} options={[
          { value: "all", label: "Everything" }, { value: "need", label: `Needs ${name}` }, { value: "check", label: "To check", count: nCheck }, { value: "ready", label: "Ready" },
        ]} />
        <div className="flex w-full flex-wrap gap-2 lg:w-auto">
          <select aria-label="Movies or TV" className="field min-h-12! w-auto! flex-1" value={kind} onChange={(e) => setQuery({ kind: e.target.value || null })}><option value="">Movies and TV</option><option value="movie">Movies</option><option value="show">TV shows</option></select>
          <select aria-label="Order" className="field min-h-12! w-auto! flex-1" value={sort} onChange={(e) => setQuery({ sort: e.target.value || null })}><option value="">A to Z</option><option value="new">Newest first</option></select>
          <SearchField label="Search your library" placeholder="Search movies and shows" value={q} onChange={setQ} />
        </div>
      </div>
      {shown.length ? (
        <ul className={`grid grid-cols-[repeat(auto-fill,minmax(min(190px,44%),1fr))] gap-x-3.5 gap-y-6 sm:gap-x-5 sm:gap-y-7 ${picked.length ? "pb-40 md:pb-24" : ""}`}>
          {shown.map((i) => <li key={keyOf(i)} className="-m-2 p-2"><Tile item={i} picked={sel.has(keyOf(i)) && canPick(i)} onPick={onPick} lang={lang} /></li>)}
        </ul>
      ) : <p className="text-lg text-mute">Nothing matches. Try another filter or a shorter search.</p>}
      {picked.length > 0 && <PickBar picked={picked} onClear={() => setSel(new Set())} />}
    </>
  );
}
