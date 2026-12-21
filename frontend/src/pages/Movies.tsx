import { useEffect, useState } from "react";
import { Badges, DelayEditor, movieTitle, patchItem, Poster, StatusText, TranslateDialog, useTranslate, wants } from "../components/media";
import { Button, Check, Chips, Empty, Icon, LinkButton, Loading, PageHead, Pager, Problem, Toggle, useAction, useUi } from "../components/ui";
import { api, useApi, type MediaItem, type Movie, type Page, type Settings, type Status, type Sub } from "../lib/api";
import { ago, plural } from "../lib/format";
import { useDebounced, useLive } from "../lib/live";
import { Link, setQuery, useLocation } from "../lib/router";

export const SIZE = 50;

export function SearchBox({ placeholder }: { placeholder: string }) {
  const { query } = useLocation();
  const q = query.get("q") ?? "";
  const [v, setV] = useState(q);
  useEffect(() => setV(q), [q]);
  useEffect(() => {
    if (v === q) return;
    const t = setTimeout(() => setQuery({ q: v }), 250);
    return () => clearTimeout(t);
  }, [v]);
  return (
    <label className="relative block w-full sm:w-72">
      <span className="sr-only">{placeholder}</span>
      <Icon name="search" className="pointer-events-none absolute top-3.5 left-3.5 text-mute" />
      <input type="search" className="field pl-11!" placeholder={placeholder} value={v} onChange={(e) => setV(e.target.value)} />
    </label>
  );
}

export function SortSelect() {
  const { query } = useLocation();
  return (
    <select aria-label="Sort by" className="field w-auto!" value={query.get("sort") ?? "title"} onChange={(e) => setQuery({ sort: e.target.value === "title" ? null : e.target.value })}>
      <option value="title">Title</option>
      <option value="added">Recently added</option>
      <option value="year">Year</option>
    </select>
  );
}

export function SyncButton() {
  const { busy, run } = useAction();
  const { toast } = useUi();
  const [syncing, setSyncing] = useState(false);
  useLive({
    "task.state": (t) => {
      if (t.name !== "library_sync") return;
      setSyncing(t.status === "running");
      if (t.status !== "running") toast(t.message || "Library synced", { tone: t.status === "ok" ? "ok" : "bad" });
    },
  });
  return (
    <Button icon="refresh" busy={!!busy || syncing} onClick={() => run("sync", async () => { await api.post("/library/sync"); setSyncing(true); })}>
      {syncing ? "Syncing" : "Sync library"}
    </Button>
  );
}

export function LibraryEmpty({ app, filtered }: { app: "radarr" | "sonarr"; filtered: boolean }) {
  const { data } = useApi<Status>("/status");
  const name = app === "radarr" ? "Radarr" : "Sonarr";
  if (filtered)
    return <Empty title="Nothing matches" action={<Button onClick={() => setQuery({ q: null, filter: null })}>Clear filters</Button>}>Try another filter or search.</Empty>;
  if (data && !data[app])
    return (
      <Empty title={`Connect ${name} to see your ${app === "radarr" ? "movies" : "shows"}`} action={<LinkButton href="/settings/connections" variant="primary">Connect {name}</LinkButton>}>
        TransArr reads your library from {name} and shows which subtitles each title has.
      </Empty>
    );
  return <Empty title="Nothing here yet" action={<SyncButton />}>{name} is connected. Sync to load the titles that have a downloaded file.</Empty>;
}

export function BulkBar({ count, kind, onAct, onClear, busy }: { count: number; kind: string; onAct: (a: string) => void; onClear: () => void; busy: boolean }) {
  if (!count) return null;
  return (
    <div className="rise sticky bottom-20 z-20 mt-3 flex flex-wrap items-center gap-2 rounded-2xl bg-s2 p-2 pl-4 shadow-xl shadow-black md:bottom-4">
      <span className="flex-1">{plural(count, kind)} selected</span>
      <Button variant="primary" busy={busy} onClick={() => onAct("translate")}>Translate missing</Button>
      <Button disabled={busy} onClick={() => onAct("include")}>Include</Button>
      <Button disabled={busy} onClick={() => onAct("exclude")}>Exclude</Button>
      <Button variant="ghost" icon="x" aria-label="Clear selection" onClick={onClear} />
    </div>
  );
}

export function useBulk(kind: "movies" | "shows", reload: () => void) {
  const [sel, setSel] = useState<Set<number>>(new Set());
  const { toast } = useUi();
  const { busy, run } = useAction();
  const act = (action: string) =>
    run(action, async () => {
      const r = await api.post<{ queued?: number; skipped?: number; count?: number }>(`/${kind}/bulk`, { ids: [...sel], action });
      if (action !== "translate") toast(`${action === "include" ? "Included" : "Excluded"} ${plural(r.count ?? sel.size, kind.slice(0, -1))}`);
      else if (r.queued) toast(`Queued ${plural(r.queued, "translation")}${r.skipped ? `, skipped ${r.skipped}` : ""}`, { href: "/translations", hrefLabel: "View queue" });
      else toast("Nothing to translate in this selection");
      setSel(new Set());
      reload();
    });
  const pick = (id: number, on: boolean) =>
    setSel((s) => {
      const n = new Set(s);
      if (on) n.add(id);
      else n.delete(id);
      return n;
    });
  return { sel, setSel, pick, act, busy: !!busy };
}

/** A mislabelled file sits at the output path, so replacing it needs the dialog's confirmation. */
export const hasWrong = (it: MediaItem) => Object.values(it.targets).some((t) => t.state === "invalid");

export function Movies() {
  const { query } = useLocation();
  const filter = query.get("filter") ?? "all", page = Number(query.get("page") ?? 1), q = query.get("q") ?? "";
  const params = new URLSearchParams({ filter, q, sort: query.get("sort") ?? "title", page: String(page), size: String(SIZE) });
  const { data, error, reload, setData } = useApi<Page<Movie>>(`/movies?${params}`);
  const { go, busy } = useTranslate();
  const { run } = useAction();
  const [dialog, setDialog] = useState<{ m: Movie; s: Sub | null } | null>(null);
  const bulk = useBulk("movies", reload);
  const soon = useDebounced(reload);
  const patch = (id: number, f: (m: Movie) => Movie) => setData((d) => d && { ...d, items: d.items.map((m) => (m.id === id ? f(m) : m)) });
  useLive({
    "request.progress": (r) => { if (r.movie_id) patch(r.movie_id, (m) => patchItem(m, r)); },
    "request.created": (r) => { if (r.movie_id) patch(r.movie_id, (m) => patchItem(m, r)); },
    "request.deleted": soon,
    reconnected: soon,
    "library.changed": (e) => { if (e.kind === "movies") soon(); },
  });
  const items = data?.items ?? [];
  const filtered = filter !== "all" || !!q;
  const all = items.length > 0 && items.every((m) => bulk.sel.has(m.id));
  return (
    <>
      <PageHead title="Movies" sub={data && (filtered ? plural(data.total, "match", "matches") : plural(data.total, "movie"))}><SyncButton /></PageHead>
      <div className="mb-3 flex flex-wrap items-center gap-2"><SearchBox placeholder="Search movies" /><SortSelect /></div>
      <div className="mb-4">
        <Chips label="Filter movies" value={filter} onChange={(v) => setQuery({ filter: v === "all" ? null : v })} options={[
          { value: "all", label: "All" }, { value: "missing", label: "Missing target" }, { value: "translating", label: "Translating" },
          { value: "needs_review", label: "Needs review" }, { value: "has_source", label: "Has source" }, { value: "no_source", label: "No source" },
          { value: "no_subtitles", label: "No subtitles" }, { value: "excluded", label: "Excluded" }, { value: "file_missing", label: "File not found" },
        ]} />
      </div>
      {error ? <Problem message={error} retry={reload} /> : !data ? <Loading /> : !items.length ? <LibraryEmpty app="radarr" filtered={filtered} /> : (
        <>
          <div className="flex items-center text-sm text-mute">
            <Check label="Select all on this page" checked={all} onChange={(v) => bulk.setSel(v ? new Set(items.map((m) => m.id)) : new Set())} />
            Select all on this page
          </div>
          <ul className="overflow-hidden rounded-2xl bg-s1">
            {items.map((m) => (
              <li key={m.id} className={`flex min-h-18 items-center gap-3 py-2 pr-2 pl-1 hover:bg-s2/60 ${m.include ? "" : "[&_.dim]:opacity-55"}`}>
                <Check label={`Select ${m.title}`} checked={bulk.sel.has(m.id)} onChange={(v) => bulk.pick(m.id, v)} />
                <span className="dim hidden sm:block"><Poster url={m.poster_url} /></span>
                <div className="min-w-0 flex-1 gap-4 lg:flex lg:items-center">
                  <Link href={`/movies/${m.id}`} className="dim block min-w-0 py-1 font-medium break-words hover:text-accent lg:w-[38%] lg:shrink-0">
                    {m.title} <span className="num font-normal text-mute">{m.year}</span>
                    {!m.monitored && <span className="ml-2 text-sm font-normal text-mute">unmonitored</span>}
                  </Link>
                  <Badges item={m} onPick={(s) => setDialog({ m, s })} />
                </div>
                <span className="hidden w-26 text-right sm:block">
                  {wants(m) && m.source && <Button busy={busy === `movies${m.id}`} onClick={() => (hasWrong(m) ? setDialog({ m, s: null }) : go("movies", m.id, movieTitle(m)))}>Translate</Button>}
                </span>
                <Toggle label={`Include ${m.title} in automatic translation`} checked={m.include} onChange={(include) => run("inc", async () => { await api.patch(`/movies/${m.id}`, { include }); patch(m.id, (x) => ({ ...x, include })); })} />
              </li>
            ))}
          </ul>
          <Pager page={page} size={SIZE} total={data.total} onPage={(p) => setQuery({ page: String(p) })} />
          <BulkBar count={bulk.sel.size} kind="movie" busy={bulk.busy} onAct={bulk.act} onClear={() => bulk.setSel(new Set())} />
        </>
      )}
      {dialog && <TranslateDialog kind="movies" item={dialog.m} title={movieTitle(dialog.m)} initial={dialog.s} onClose={() => setDialog(null)} />}
    </>
  );
}

export function MovieDetail({ id }: { id: number }) {
  const { data: m, error, reload, setData } = useApi<Movie>(`/movies/${id}`);
  const { data: settings } = useApi<Settings>("/settings");
  const [dialog, setDialog] = useState<{ s: Sub | null } | null>(null);
  const { busy, run } = useAction();
  const soon = useDebounced(reload);
  useLive({
    "request.progress": (r) => { if (r.movie_id === id) { setData((d) => d && patchItem(d, r)); soon(); } },
    "request.created": (r) => { if (r.movie_id === id) soon(); },
    "request.deleted": soon,
    reconnected: soon,
    "library.changed": (e) => { if (e.kind === "movies") soon(); },
  });
  const back = { href: "/movies", label: "Movies" };
  if (error) return <><PageHead title="Movie" back={back} /><Problem message={error} retry={reload} /></>;
  if (!m) return <Loading />;
  const setInclude = (include: boolean) => run("inc", async () => { await api.patch(`/movies/${id}`, { include }); setData((d) => d && { ...d, include }); });
  const setDelay = (h: number | null) => run("delay", async () => { await api.patch(`/movies/${id}`, h === null ? { clear_delay: true } : { delay_hours: h }); setData((d) => d && { ...d, delay_hours: h }); });
  return (
    <>
      <PageHead title={movieTitle(m)} back={back} sub={`Added ${ago(m.added_at)}`}>
        <Button icon="refresh" busy={busy === "rescan"} onClick={() => run("rescan", async () => { await api.post(`/movies/${id}/rescan`); await reload(); })}>Rescan</Button>
        {m.source && <Button variant="primary" onClick={() => setDialog({ s: null })}>Translate</Button>}
      </PageHead>
      <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
        <div className="grid content-start gap-4">
          <section className="flex gap-5 rounded-2xl bg-s1 p-5">
            <Poster url={m.poster_url} size="lg" />
            <div className="min-w-0 flex-1">
              <h2 className="mb-3 font-semibold">Subtitles</h2>
              <Badges item={m} onPick={(s) => setDialog({ s })} />
              <p className="mt-4 text-sm wrap-anywhere text-mute">{m.file_path}</p>
              {m.file_missing && (
                <p className="mt-2 text-sm text-bad">
                  Radarr reports this file, but TransArr can't see it at that path. <Link href="/settings/connections" className="underline">Check path mapping</Link>
                </p>
              )}
            </div>
          </section>
          {!!m.requests?.length && (
            <section className="rounded-2xl bg-s1 p-2">
              <h2 className="px-3 py-2 font-semibold">Translation history</h2>
              {m.requests.map((r) => (
                <Link key={r.id} href={`/translations/${r.id}`} className="flex min-h-14 flex-wrap items-center gap-x-4 rounded-xl px-3 hover:bg-s2">
                  <span className="uppercase">{r.source_lang ?? "?"} → {r.target_lang}</span>
                  <StatusText status={r.status} progress={r.progress} />
                  <span className="ml-auto text-sm text-mute">{ago(r.completed_at ?? r.created_at)}</span>
                </Link>
              ))}
            </section>
          )}
        </div>
        <section className="grid content-start gap-5 rounded-2xl bg-s1 p-5">
          <h2 className="font-semibold">Automation</h2>
          <div className="flex items-center gap-3">
            <span className="flex-1">Include in automatic translation</span>
            <Toggle label="Include in automatic translation" checked={m.include} onChange={setInclude} />
          </div>
          <DelayEditor value={m.delay_hours} fallback={settings?.movie_delay_hours ?? 6} onSave={setDelay} />
        </section>
      </div>
      {dialog && <TranslateDialog kind="movies" item={m} title={movieTitle(m)} initial={dialog.s} onClose={() => setDialog(null)} />}
    </>
  );
}
