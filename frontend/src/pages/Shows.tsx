import { useState } from "react";
import { Badges, DelayEditor, patchItem, Poster, TranslateDialog, useTranslate, wants } from "../components/media";
import { Button, Check, Chips, Icon, Loading, PageHead, Pager, Problem, Toggle, useAction, useUi } from "../components/ui";
import { api, useApi, type Episode, type Page, type Season, type Settings, type Show, type ShowDetail as Detail, type Sub } from "../lib/api";
import { plural } from "../lib/format";
import { useDebounced, useLive } from "../lib/live";
import { Link, setQuery, useLocation } from "../lib/router";
import { BulkBar, hasWrong, LibraryEmpty, SearchBox, SIZE, SortSelect, SyncButton, useBulk } from "./Movies";

function Rollup({ s }: { s: Show }) {
  const have = Math.max(0, s.episodes - s.missing - s.file_missing);
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
      <span className="num flex items-center gap-2">
        <span className="h-1.5 w-20 overflow-hidden rounded-full bg-s3" aria-hidden>
          <span className="block h-full rounded-full bg-ok" style={{ width: `${s.episodes ? (100 * have) / s.episodes : 0}%` }} />
        </span>
        {s.missing ? `${s.missing} of ${s.episodes} missing` : `${plural(s.episodes, "episode")}, none missing`}
      </span>
      {s.translating > 0 && <span className="num text-accent">{s.translating} translating</span>}
      {s.needs_review > 0 && <span className="num inline-flex items-center gap-1 text-warn"><Icon name="warn" size={14} />{s.needs_review} to review</span>}
      {s.no_source > 0 && <span className="num text-mute">{s.no_source} without a source</span>}
      {s.file_missing > 0 && <span className="num inline-flex items-center gap-1 text-bad"><Icon name="warn" size={14} />{plural(s.file_missing, "file")} not found</span>}
    </div>
  );
}

export function Shows() {
  const { query } = useLocation();
  const filter = query.get("filter") ?? "all", page = Number(query.get("page") ?? 1), q = query.get("q") ?? "";
  const params = new URLSearchParams({ filter, q, sort: query.get("sort") ?? "title", page: String(page), size: String(SIZE) });
  const { data, error, reload, setData } = useApi<Page<Show>>(`/shows?${params}`);
  const { run } = useAction();
  const bulk = useBulk("shows", reload);
  const soon = useDebounced(reload, 1500);
  useLive({
    "request.created": (r) => { if (r.episode_id) soon(); },
    "request.progress": (r) => { if (r.episode_id && r.status !== "in_progress") soon(); },
    "request.deleted": soon,
    reconnected: soon,
    "library.changed": (e) => { if (e.kind === "shows") soon(); },
  });
  const items = data?.items ?? [];
  const filtered = filter !== "all" || !!q;
  return (
    <>
      <PageHead title="TV shows" sub={data && (filtered ? plural(data.total, "match", "matches") : plural(data.total, "show"))}><SyncButton /></PageHead>
      <div className="mb-3 flex flex-wrap items-center gap-2"><SearchBox placeholder="Search shows" /><SortSelect /></div>
      <div className="mb-4">
        <Chips label="Filter shows" value={filter} onChange={(v) => setQuery({ filter: v === "all" ? null : v })} options={[
          { value: "all", label: "All" }, { value: "missing", label: "Missing target" }, { value: "translating", label: "Translating" },
          { value: "needs_review", label: "Needs review" }, { value: "no_source", label: "No source" }, { value: "excluded", label: "Excluded" },
          { value: "file_missing", label: "File not found" },
        ]} />
      </div>
      {error ? <Problem message={error} retry={reload} /> : !data ? <Loading /> : !items.length ? <LibraryEmpty app="sonarr" filtered={filtered} /> : (
        <>
          <ul className="overflow-hidden rounded-2xl bg-s1">
            {items.map((s) => (
              <li key={s.id} className="flex min-h-18 items-center gap-3 py-2 pr-2 pl-1 hover:bg-s2/60">
                <Check label={`Select ${s.title}`} checked={bulk.sel.has(s.id)} onChange={(v) => bulk.pick(s.id, v)} />
                <span className="hidden sm:block"><Poster url={s.poster_url} /></span>
                <div className={`min-w-0 flex-1 gap-4 lg:flex lg:items-center ${s.include ? "" : "opacity-55"}`}>
                  <Link href={`/shows/${s.id}`} className="block py-1 font-medium break-words hover:text-accent lg:w-[38%] lg:shrink-0">
                    {s.title} <span className="num font-normal text-mute">{s.year}</span>
                  </Link>
                  <Rollup s={s} />
                </div>
                <Toggle label={`Include ${s.title} in automatic translation`} checked={s.include} onChange={(include) => run("inc", async () => {
                  await api.patch(`/shows/${s.id}`, { include });
                  setData((d) => d && { ...d, items: d.items.map((x) => (x.id === s.id ? { ...x, include } : x)) });
                })} />
              </li>
            ))}
          </ul>
          <Pager page={page} size={SIZE} total={data.total} onPage={(p) => setQuery({ page: String(p) })} />
          <BulkBar count={bulk.sel.size} kind="show" busy={bulk.busy} onAct={bulk.act} onClear={() => bulk.setSel(new Set())} />
        </>
      )}
    </>
  );
}

export function ShowDetail({ id }: { id: number }) {
  const { data: show, error, reload, setData } = useApi<Detail>(`/shows/${id}`);
  const { data: settings } = useApi<Settings>("/settings");
  const [open, setOpen] = useState<Set<number> | null>(null);
  const [dialog, setDialog] = useState<{ e: Episode; s: Sub | null } | null>(null);
  const { toast } = useUi();
  const { busy, run } = useAction();
  const tr = useTranslate();
  const soon = useDebounced(reload, 800);
  const patchEp = (eid: number, f: (e: Episode) => Episode) =>
    setData((d) => d && { ...d, seasons: d.seasons.map((s) => ({ ...s, episodes: s.episodes.map((e) => (e.id === eid ? f(e) : e)) })) });
  useLive({
    "request.progress": (r) => { if (r.episode_id) patchEp(r.episode_id, (e) => patchItem(e, r)); },
    "request.created": (r) => { if (r.episode_id) patchEp(r.episode_id, (e) => patchItem(e, r)); },
    "request.deleted": soon,
    reconnected: soon,
    "library.changed": (e) => { if (e.kind === "shows") soon(); },
  });
  const back = { href: "/shows", label: "TV shows" };
  if (error) return <><PageHead title="Show" back={back} /><Problem message={error} retry={reload} /></>;
  if (!show) return <Loading />;

  const translate = (path: string, key: string) => run(key, async () => {
    const r = await api.post<{ queued: number; skipped: number }>(path);
    if (r.queued) toast(`Queued ${plural(r.queued, "episode")}`, { href: "/translations", hrefLabel: "View queue" });
    else toast("No episodes here can be translated right now", { tone: "bad" });
  });
  // Until the user opens or closes a season, show the first one listed.
  const opened = open ?? new Set(show.seasons.slice(0, 1).map((s) => s.id));
  const flip = (s: Season) => {
    const n = new Set(opened);
    if (n.has(s.id)) n.delete(s.id);
    else n.add(s.id);
    setOpen(n);
  };
  const seasonName = (s: Season) => (s.number === 0 ? "Specials" : `Season ${s.number}`);
  const epTitle = (e: Episode) => `${show.title} S${String(e.season_number).padStart(2, "0")}E${String(e.episode_number).padStart(2, "0")}`;
  return (
    <>
      <PageHead title={show.year ? `${show.title} (${show.year})` : show.title} back={back} sub={show.missing ? `${show.missing} of ${plural(show.episodes, "episode")} missing a subtitle` : `${plural(show.episodes, "episode")}, none missing`}>
        {show.missing > 0 && <Button variant="primary" busy={busy === "show"} onClick={() => translate(`/shows/${id}/translate`, "show")}>Translate missing</Button>}
      </PageHead>
      <section className="mb-4 flex flex-wrap items-start gap-x-10 gap-y-4 rounded-2xl bg-s1 p-5">
        <div className="flex items-center gap-3 sm:pt-6">
          <Toggle label="Include in automatic translation" checked={show.include} onChange={(include) => run("inc", async () => { await api.patch(`/shows/${id}`, { include }); setData((d) => d && { ...d, include }); })} />
          <span>Include in automatic translation</span>
        </div>
        <DelayEditor value={show.delay_hours} fallback={settings?.show_delay_hours ?? 6} onSave={(h) => run("delay", async () => {
          await api.patch(`/shows/${id}`, h === null ? { clear_delay: true } : { delay_hours: h });
          setData((d) => d && { ...d, delay_hours: h });
        })} />
      </section>
      <div className="grid gap-3">
        {show.seasons.map((s) => (
          <section key={s.id} className="rounded-2xl bg-s1">
            <div className="flex flex-wrap items-center gap-2 p-2">
              <h2 className="min-w-0 flex-1">
                <button type="button" aria-expanded={opened.has(s.id)} onClick={() => flip(s)} className="flex min-h-12 w-full items-center gap-2 rounded-xl px-2 text-left font-semibold hover:bg-s2">
                  <Icon name={opened.has(s.id) ? "down" : "next"} size={18} />
                  {seasonName(s)}
                  <span className="num text-sm font-normal text-mute">{s.missing ? `${s.missing} of ${s.episodes.length} missing` : plural(s.episodes.length, "episode")}</span>
                </button>
              </h2>
              {s.missing > 0 && <Button busy={busy === `s${s.id}`} onClick={() => translate(`/seasons/${s.id}/translate`, `s${s.id}`)}>Translate season</Button>}
              <Toggle label={`Include ${seasonName(s)} in automatic translation`} checked={s.include} onChange={(include) => run("inc", async () => {
                await api.patch(`/seasons/${s.id}`, { include });
                setData((d) => d && { ...d, seasons: d.seasons.map((x) => (x.id === s.id ? { ...x, include } : x)) });
              })} />
            </div>
            {opened.has(s.id) && (
              <ul className="pb-2">
                {s.episodes.map((e) => (
                  <li key={e.id} className={`flex min-h-15 items-center gap-3 py-1.5 pr-2 pl-4 hover:bg-s2/60 ${show.include && s.include && e.include ? "" : "[&_.dim]:opacity-55"}`}>
                    <span className="dim num w-7 shrink-0 text-right text-mute">{e.episode_number}</span>
                    <div className="min-w-0 flex-1 gap-4 lg:flex lg:items-center">
                      <span className="dim block break-words lg:w-[36%] lg:shrink-0" title={e.file_path ?? undefined}>{e.title ?? "Untitled"}</span>
                      <Badges item={e} onPick={(sub) => setDialog({ e, s: sub })} />
                    </div>
                    <span className="hidden w-26 text-right sm:block">
                      {wants(e) && e.source && <Button busy={tr.busy === `episodes${e.id}`} onClick={() => (hasWrong(e) ? setDialog({ e, s: null }) : tr.go("episodes", e.id, epTitle(e)))}>Translate</Button>}
                    </span>
                    <Toggle label={`Include episode ${e.episode_number} in automatic translation`} checked={e.include} onChange={(include) => run("inc", async () => { await api.patch(`/episodes/${e.id}`, { include }); patchEp(e.id, (x) => ({ ...x, include })); })} />
                  </li>
                ))}
              </ul>
            )}
          </section>
        ))}
      </div>
      {dialog && <TranslateDialog kind="episodes" item={dialog.e} title={epTitle(dialog.e)} initial={dialog.s} onClose={() => setDialog(null)} />}
    </>
  );
}
