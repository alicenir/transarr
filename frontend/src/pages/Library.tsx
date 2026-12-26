import { memo, useCallback, useDeferredValue, useEffect, useMemo, useState } from "react";
import { Poster, SmallPoster } from "../components/media";
import { Button, Chips, Empty, Icon, LinkButton, Loading, PageHead, Problem, SearchField, TONE, useAction, type Tone } from "../components/ui";
import { api, useApi, type Estimate, type ScopeBody, type Settings, type Wall, type WallItem } from "../lib/api";
import { count, duration, about, plural } from "../lib/format";
import { useTarget } from "../lib/langs";
import { useDebounced, useLive } from "../lib/live";
import { Link, setQuery, useLocation, useScrollMemory } from "../lib/router";
import { translate } from "../lib/scope";

type Kind = "all" | "movie" | "show";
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

/** The round select control on a poster or row; the poster itself opens the title. */
function PickBox({ item, picked, onPick, className = "" }: { item: WallItem; picked: boolean; onPick: (i: WallItem) => void; className?: string }) {
  return (
    <button type="button" aria-pressed={picked} aria-label={`Select ${item.title}`} title={picked ? "Selected" : "Select to translate"} onClick={() => onPick(item)}
      className={`group/pick grid h-12 w-12 place-items-center ${className}`}>
      <span className={`press grid h-8 w-8 place-items-center rounded-full ${picked ? "bg-accent text-deep shadow-[0_0_0_3px_#000]" : "bg-black/55 text-transparent shadow-[inset_0_0_0_2px_rgb(255_255_255/0.85),0_2px_8px_rgb(0_0_0/0.6)] backdrop-blur-sm group-hover/pick:text-white/70"}`}>
        <Icon name="check" size={18} />
      </span>
    </button>
  );
}

const Progress = ({ value }: { value?: number | null }) => (
  <span className="block h-2 overflow-hidden rounded-full bg-black/70"><span className="grow block h-full rounded-full bg-accent shadow-[0_0_10px_var(--color-accent)]" style={{ width: `${value ?? 0}%` }} /></span>
);

const Tile = memo(function Tile({ item, picked, onPick, lang }: { item: WallItem; picked: boolean; onPick: (i: WallItem) => void; lang: string }) {
  const [text, tone] = say(item, lang);
  const href = `/${item.kind}/${item.id}`;
  return (
    <article className="group relative flex min-w-0 flex-col gap-2.5">
      <Link href={href} aria-label={item.title} className={`lift relative block aspect-2/3 w-full overflow-hidden rounded-ctl shadow-[0_14px_30px_-14px_#000] ${picked ? "outline-3 outline-offset-3 outline-accent" : ""}`}>
        <Poster url={item.poster_url} title={item.title} />
        <span aria-hidden className="pointer-events-none absolute inset-0 rounded-[inherit] shadow-[inset_0_0_0_1px_rgb(255_255_255/0.1)] transition-shadow group-hover:shadow-[inset_0_0_0_1px_rgb(255_255_255/0.28)]" />
        {!!item.counts.busy && <span className="absolute inset-x-3 bottom-3"><Progress value={item.progress} /></span>}
      </Link>
      {canPick(item) && <PickBox item={item} picked={picked} onPick={onPick} className="absolute top-0.5 left-0.5" />}
      <div>
        <Link href={href} className="block py-0.5 text-lg leading-snug font-medium break-words hover:text-accent">{item.title}</Link>
        <span className={`text-sm ${tone === "plain" ? "" : TONE[tone]}`}>{text}</span>
      </div>
    </article>
  );
});

/** One line per title, for scanning a big library. */
const Row = memo(function Row({ item, picked, onPick, lang }: { item: WallItem; picked: boolean; onPick: (i: WallItem) => void; lang: string }) {
  const [text, tone] = say(item, lang);
  return (
    <div className={`relative flex min-h-16 items-center gap-3 rounded-ctl py-1.5 pr-3 pl-1 hover:bg-s2 ${picked ? "bg-s2" : ""}`}>
      {canPick(item) ? <PickBox item={item} picked={picked} onPick={onPick} className="relative z-10" /> : <span className="w-12 shrink-0" />}
      <SmallPoster url={item.poster_url} title={item.title} />
      <Link href={`/${item.kind}/${item.id}`} className="min-w-0 flex-1 font-medium break-words after:absolute after:inset-0 after:rounded-ctl hover:text-accent">
        {item.title}
        <span className="block text-sm font-normal text-mute">{item.kind === "show" ? "TV show" : "Movie"}<span className={`sm:hidden ${tone === "plain" ? "text-soft" : TONE[tone]}`}> · {text}</span></span>
      </Link>
      <span className={`hidden w-56 shrink-0 text-right text-sm sm:block ${tone === "plain" ? "" : TONE[tone]}`}>{text}</span>
      {!!item.counts.busy && <span className="w-16 shrink-0 sm:w-24"><Progress value={item.progress} /></span>}
    </div>
  );
});

type View = "posters" | "list";
const VIEW_KEY = "transarr:library-view";
const KIND_KEY = "transarr:library-kind";
const ORDERS = <><option value="">A to Z</option><option value="new">Newest first</option></>;
const KINDS: { value: Kind; label: string; short?: string }[] = [{ value: "all", label: "All" }, { value: "movie", label: "Movies" }, { value: "show", label: "TV" }];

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
  const movies = scope.movies?.length ?? 0;
  const p = est?.levels[settings?.context_level ?? "scene"];
  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-[calc(60px+env(safe-area-inset-bottom))] z-20 px-3 pb-3 md:bottom-0 md:pb-6">
      <div role="region" aria-label="Selection" className="rise pointer-events-auto mx-auto flex max-w-[1360px] flex-wrap items-center gap-x-7 gap-y-3 rounded-card bg-s3 p-3 pl-5 shadow-[0_-20px_60px_#000] sm:p-4 sm:pl-6">
        <strong className="text-xl font-semibold">{[movies && plural(movies, "movie"), titles > movies && plural(titles - movies, "episode")].filter(Boolean).join(" and ")} selected</strong>
        <span className="num text-soft">{est && p && `${plural(est.lines, "line")}, ${p.cost_usd === null ? "" : `${about(p.cost_usd)} and `}${duration(p.seconds)}`}</span>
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
  const { name, wanted: lang, status } = useTarget();
  const { query } = useLocation();
  const filter = (query.get("show") as Filter) ?? "all";
  const items = data?.items ?? [];
  const both = items.some((i) => i.kind === "movie") && items.some((i) => i.kind === "show");
  const kind = (both ? query.get("kind") ?? localStorage.getItem(KIND_KEY) ?? "all" : "all") as Kind;
  const setKind = (v: Kind) => { localStorage.setItem(KIND_KEY, v); setQuery({ kind: v }); };
  const sort = query.get("sort") ?? "";
  const [q, setQ] = useState(query.get("q") ?? "");
  const words = useDeferredValue(q.trim().toLowerCase());
  const inUrl = query.get("q") ?? "";
  useEffect(() => { // keep the search in the address, so it's still there when coming back
    const t = setTimeout(() => { if (inUrl !== q.trim()) setQuery({ q: q.trim() || null }); }, 400);
    return () => clearTimeout(t);
  }, [q, inUrl]);
  const [view, setViewState] = useState<View>(() => (localStorage.getItem(VIEW_KEY) === "list" ? "list" : "posters"));
  const setView = (v: View) => { setViewState(v); localStorage.setItem(VIEW_KEY, v); };
  useScrollMemory(!!data);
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
    "library.changed": (e) => { setSync(({ [e.kind]: _, folders: _f, ...rest }) => rest); soon(); },
    "sync.progress": (e) => setSync((s) => ({ ...s, [e.kind]: [e.done, e.total] })),
    "task.state": (e) => { if (e.name.endsWith("_sync")) soon(); },
  });
  const onPick = useCallback((i: WallItem) => setSel((s) => { const n = new Set(s); if (!n.delete(keyOf(i))) n.add(keyOf(i)); return n; }), []);
  const picked = useMemo(() => items.filter((i) => sel.has(keyOf(i)) && canPick(i)), [items, sel]);
  const [shown, elsewhere] = useMemo(() => {
    const test: Record<Filter, (i: WallItem) => boolean> = { all: () => true, need: canPick, check: (i) => !!i.counts.check, ready: (i) => i.state === "ready" && !!i.counts.ready };
    const l = items.filter((i) => (test[filter] ?? test.all)(i) && (!words || i.title.toLowerCase().includes(words)));
    const here = l.filter((i) => kind === "all" || i.kind === kind);
    if (sort === "new") here.sort((a, b) => (b.added_at ?? "").localeCompare(a.added_at ?? ""));
    return [here, l.length - here.length];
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
          ? <Empty title="This takes a few minutes the first time" action={<Loading />}>{running.length ? `${count(running.reduce((a, [d]) => a + d, 0))} of ${count(running.reduce((a, [, t]) => a + t, 0))} titles checked for subtitles. Posters show up here as soon as it's done.` : "Posters show up here as soon as they are read."}</Empty>
          : data.connected
            ? <Empty title="No titles yet" action={<Button variant="primary" busy={busy === "sync"} onClick={doSync}>Look for titles</Button>}>{status?.folders ? <>TransArr found no movies or shows in your folders yet. Files whose names it can&apos;t read are listed in <Link href="/settings/connections" className="text-accent underline underline-offset-4">Settings, Connections</Link>.</> : "Radarr and Sonarr are connected. Look now to read your movies and shows from them."}</Empty>
            : <Empty title="Show TransArr your movies and shows" action={<LinkButton href="/start" variant="primary">Open the quick start</LinkButton>}>Connect Radarr and Sonarr, or pick a folder. TransArr saves new subtitles next to your videos.</Empty>}
      </>
    );
  }
  // every number, and what the buttons do, is about the kind on screen
  const mine = kind === "all" ? items : items.filter((i) => i.kind === kind);
  const [one, total] = kind === "movie" ? ["movie", mine.length] : kind === "show" ? ["episode", mine.reduce((a, i) => a + i.total, 0)] : ["title", data.total];
  const need = kind === "movie" ? data.need.movies : kind === "show" ? data.need.episodes : data.need.movies + data.need.episodes;
  const parts = [data.need.movies && plural(data.need.movies, "movie"), data.need.episodes && plural(data.need.episodes, "episode")].filter(Boolean).join(" and ");
  const ofAll = `ut of ${kind === "all" ? count(total) : plural(total, one)} in your library`;
  const tally = (...states: (keyof WallItem["counts"])[]) => mine.reduce((a, i) => a + (i.include ? states.reduce((n, s) => n + (i.counts[s] ?? 0), 0) : 0), 0);
  const busyNow = tally("busy"), stuck = tally("none", "wrong", "lost");
  // never claim more than is true: waiting titles and titles without a usable subtitle don't have the language yet
  const [title, sub] = need ? [`${plural(need, one)} ${need === 1 ? "needs" : "need"} ${lang}`, kind === "all" ? `${parts}, o${ofAll}` : `O${ofAll}`]
    : busyNow ? [`${plural(busyNow, one)} on the way`, `Being translated or waiting in the queue, o${ofAll}`]
      : stuck ? ["Nothing left to translate", `${plural(stuck, one)} ${stuck === 1 ? "has" : "have"} no usable subtitle or video. The reason is under the poster.`]
        : [kind === "all" ? `Everything has ${lang}` : `Every ${one} has ${lang}`, `${kind === "all" ? plural(total, "movie or episode", "movies and episodes") : plural(total, one)} in your library`];
  const nCheck = mine.filter((i) => i.counts.check).length;
  return (
    <>
      <PageHead title={title} sub={sub} tabs={both && <Chips<Kind> label="Movies or TV" value={kind} onChange={setKind} options={KINDS} />}>
        {!need && busyNow > 0 && <LinkButton href="/queue">Open the queue</LinkButton>}
        {need > 0 && <>
          <Button onClick={() => { setSel(new Set(mine.filter(canPick).map(keyOf))); setQuery({ show: "need" }); }}>Select all missing</Button>
          <Button variant="primary" onClick={() => translate(kind === "all" ? { all_missing: true } : { [`${kind}s`]: mine.filter(canPick).map((i) => i.id) })}>Translate all {count(need)}</Button>
        </>}
      </PageHead>
      {status?.services === 0 && (
        <div className="flex flex-wrap items-center gap-x-5 gap-y-3 rounded-card bg-info-bg p-[18px] text-info">
          <p className="min-w-0 flex-1 basis-64"><strong className="font-semibold">One step left:</strong> choose the AI service that translates.</p>
          <LinkButton href="/start/ai" variant="primary">Choose a service</LinkButton>
        </div>
      )}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <Chips<Filter> label="Show" value={filter} onChange={(v) => setQuery({ show: v === "all" ? null : v })} options={[
          { value: "all", label: "Any status", short: "Any" }, { value: "need", label: `Needs ${name}`, short: "Missing" }, { value: "check", label: "To check", count: nCheck }, { value: "ready", label: "Ready" },
        ]} />
        {/* on a phone: the search with two small buttons beside it */}
        <div className="flex w-full gap-2 sm:flex-wrap lg:w-auto">
          {both && (
            <div role="group" aria-label="Movies or TV" className="flex shrink-0 rounded-ctl bg-s1 p-1 max-sm:hidden">
              {KINDS.map((k) => <button key={k.value} type="button" aria-pressed={kind === k.value} onClick={() => setKind(k.value)} className={`press h-10 rounded-chip px-4 font-medium ${kind === k.value ? "bg-s3 text-white" : "text-mute hover:text-text"}`}>{k.label}</button>)}
            </div>
          )}
          <select aria-label="Order" className="field min-h-12! w-auto! flex-1 max-sm:hidden" value={sort} onChange={(e) => setQuery({ sort: e.target.value || null })}>{ORDERS}</select>
          <SearchField label="Search your library" placeholder={kind === "movie" ? "Search movies" : kind === "show" ? "Search shows" : "Search titles"} value={q} onChange={setQ} />
          <label className={`relative grid h-12 w-12 shrink-0 place-items-center rounded-ctl bg-s2 has-focus-visible:outline-3 has-focus-visible:outline-accent sm:hidden ${sort ? "text-accent" : "text-soft"}`}>
            <Icon name="sort" />
            <select aria-label="Order" className="absolute inset-0 appearance-none opacity-0" value={sort} onChange={(e) => setQuery({ sort: e.target.value || null })}>{ORDERS}</select>
          </label>
          <button type="button" aria-label={view === "list" ? "Show as posters" : "Show as a list"} onClick={() => setView(view === "list" ? "posters" : "list")} className="press grid h-12 w-12 shrink-0 place-items-center rounded-ctl bg-s2 text-soft sm:hidden"><Icon name={view === "list" ? "grid" : "list"} /></button>
          <div role="group" aria-label="Show as" className="flex shrink-0 rounded-ctl bg-s1 p-1 max-sm:hidden">
            {(["posters", "list"] as const).map((v) => (
              <button key={v} type="button" aria-pressed={view === v} aria-label={v === "posters" ? "Posters" : "List"} title={v === "posters" ? "Posters" : "List"} onClick={() => setView(v)}
                className={`press grid h-10 w-11 place-items-center rounded-chip ${view === v ? "bg-s3 text-white" : "text-mute hover:text-text"}`}><Icon name={v === "posters" ? "grid" : "list"} /></button>
            ))}
          </div>
        </div>
      </div>
      {!shown.length ? (
        elsewhere ? <div className="flex flex-wrap items-center gap-x-5 gap-y-3"><p className="text-lg text-mute">Nothing in {kind === "movie" ? "Movies" : "TV"}, but {plural(elsewhere, "match", "matches")} in {kind === "movie" ? "TV" : "Movies"}.</p><Button onClick={() => setKind(kind === "movie" ? "show" : "movie")}>Show {kind === "movie" ? "TV" : "Movies"}</Button></div>
          : <p className="text-lg text-mute">Nothing matches. Try another filter or a shorter search.</p>
      ) : view === "list" ? (
        <ul className={`card flex flex-col p-2! sm:p-3! ${picked.length ? "mb-40 md:mb-24" : ""}`}>
          {shown.map((i) => <li key={keyOf(i)} className="line-row min-w-0 [contain-intrinsic-size:auto_64px]"><Row item={i} picked={sel.has(keyOf(i)) && canPick(i)} onPick={onPick} lang={lang} /></li>)}
        </ul>
      ) : (
        <ul className={`grid grid-cols-[repeat(auto-fill,minmax(min(190px,44%),1fr))] gap-x-3.5 gap-y-6 sm:gap-x-5 sm:gap-y-7 ${picked.length ? "pb-40 md:pb-24" : ""}`}>
          {shown.map((i) => <li key={keyOf(i)} className="-m-2 p-2"><Tile item={i} picked={sel.has(keyOf(i)) && canPick(i)} onPick={onPick} lang={lang} /></li>)}
        </ul>
      )}
      {picked.length > 0 && <PickBar picked={picked} onClear={() => setSel(new Set())} />}
    </>
  );
}
