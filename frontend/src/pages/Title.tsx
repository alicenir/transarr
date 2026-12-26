import { Arrivals } from "../components/Arrivals";
import { useEffect, useState } from "react";
import { Badges, DelayEditor, isActive, movieTitle, patchItem, Poster, StatusText, TranslateDialog, wants } from "../components/media";
import { WatchNow } from "../components/WatchNow";
import { StoryPanel } from "../components/StoryPanel";
import { Button, Icon, Loading, PageHead, Problem, Toggle, useAction } from "../components/ui";
import { api, useApi, type Episode, type Movie, type Season, type Settings, type ShowDetail, type Sub } from "../lib/api";
import { ago, plural } from "../lib/format";
import { useLangs, useTarget } from "../lib/langs";
import { useDebounced, useLive } from "../lib/live";
import { Link, navigate } from "../lib/router";
import { translate } from "../lib/scope";
import { RenameTitle } from "../settings/Folders";

const back = { href: "/", label: "Library" };
export const TitlePage = ({ kind, id }: { kind: "movie" | "show"; id: number }) => (kind === "movie" ? <MoviePage id={id} /> : <ShowPage id={id} />);

function Head({ title, poster, sub, children }: { title: string; poster: string | null; sub: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="flex items-end gap-5 sm:items-center sm:gap-6">
      <span className="hidden aspect-2/3 w-[120px] shrink-0 overflow-hidden rounded-ctl sm:block"><Poster url={poster} title={title} /></span>
      <div className="min-w-0 flex-1"><PageHead title={title} back={back} sub={sub}>{children}</PageHead></div>
    </div>
  );
}

function Auto({ include, delay, fallback, onInclude, onDelay }: { include: boolean; delay: number | null; fallback: number; onInclude: (v: boolean) => void; onDelay: (h: number | null) => Promise<unknown> }) {
  return (
    <section className="card grid content-start gap-4">
      <h2>Automatic translation</h2>
      <div className="flex items-center gap-3"><span className="flex-1">Translate this on its own, and count it as missing</span><Toggle label="Include in automatic translation" checked={include} onChange={onInclude} /></div>
      <DelayEditor value={delay} fallback={fallback} onSave={onDelay} />
    </section>
  );
}

/** Only for titles from a media folder: their name was read from the file, which can go wrong. */
function Correct({ kind, id, title, year, settings, reload }: { kind: "movie" | "show"; id: number; title: string; year: number | null; settings: Settings | null; reload: () => Promise<void> }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button icon="edit" className="min-h-[60px]" onClick={() => setOpen(true)}>Correct the title</Button>
      {open && <RenameTitle kind={kind} id={id} title={title} year={year} canSearch={!!settings?.tmdb_api_key.set} onClose={() => setOpen(false)} onDone={(joins) => { setOpen(false); if (joins) navigate("/"); else void reload(); }} />}
    </>
  );
}

/** Check the title's folder when its page opens or comes back into view: files may have changed outside TransArr. */
function useLook(path: string, reload: () => Promise<void>) {
  useEffect(() => {
    const look = () => {
      if (document.visibilityState !== "visible") return;
      void api.post<{ changed: number }>(`${path}/look`).then((r) => { if (r.changed) void reload(); }).catch(() => undefined); // the page still shows what we know
    };
    look();
    document.addEventListener("visibilitychange", look);
    return () => document.removeEventListener("visibilitychange", look);
  }, [path, reload]);
}

/** Queue a title that has no subtitle, to be made from its sound first. */
async function listen(path: string, reload: () => unknown) {
  const r = await api.post<{ queued: number; reason: string | null }>(path, { source_path: "sound" });
  if (!r.queued) throw new Error(r.reason === "cannot listen" ? "Add an OpenAI service, or a speech-to-text address in Settings, AI services." : "It's already on its way.");
  await reload();
}

function MoviePage({ id }: { id: number }) {
  const { data: m, error, reload, setData } = useApi<Movie>(`/movies/${id}`);
  useLook(`/movies/${id}`, reload);
  const { data: settings } = useApi<Settings>("/settings");
  const [dialog, setDialog] = useState<{ s: Sub | null } | null>(null);
  const [nonce, setNonce] = useState(0);
  const { wanted, name } = useTarget();
  const { name: lang } = useLangs();
  const { busy, run } = useAction();
  const soon = useDebounced(reload);
  useLive({
    "request.progress": (r) => { if (r.movie_id !== id) return; setData((d) => d && patchItem(d, r)); if (r.status !== "in_progress") { soon(); setNonce((n) => n + 1); } },
    "request.created": (r) => { if (r.movie_id === id) soon(); },
    "request.deleted": soon, reconnected: soon,
    "library.changed": (e) => { if (e.kind === "movies") soon(); },
  });
  if (error && !m) return <><PageHead title="Movie" back={back} /><Problem message={error} retry={reload} /></>;
  if (!m) return <Loading />;
  const need = wants(m);
  const src = m.source;
  const state = m.file_missing ? "The video can't be found." : !need ? "" : src ? `Needs ${wanted}.` : "There is no subtitle to translate from.";
  const check = Object.values(m.targets).find((t) => t.request?.status === "needs_review")?.request;
  return (
    <>
      <Head title={m.title} poster={m.poster_url} sub={[m.year, src && `${src.lang_name} subtitle`, `added ${ago(m.added_at)}`].filter(Boolean).join(", ") + (state && `. ${state}`)}>
        {check && <Link href={`/check/${check.id}`} className="inline-flex min-h-[60px] items-center rounded-ctl bg-s2 px-5 font-semibold text-warn">Check {plural(check.flagged, "line")}</Link>}
        {!src && need && !m.file_missing && settings && settings.listen_mode !== "off" && <Button variant="primary" className="min-h-[60px] text-lg" busy={busy === "listen"} onClick={() => run("listen", () => listen(`/movies/${id}/translate`, reload))}>Make subtitles from the sound</Button>}
        {src && <Button variant="primary" className="min-h-[60px] text-lg" onClick={() => (need && Object.values(m.targets).every((t) => t.state === "missing" || t.state === "have") ? translate({ movies: [id] }) : setDialog({ s: null }))}>{need ? `Translate to ${name}` : "Translate again"}</Button>}
        {m.from_folder && <Correct kind="movie" id={id} title={m.title} year={m.year} settings={settings} reload={reload} />}
      </Head>
      <Arrivals movieId={id} />
      <WatchNow kind="movies" titles={[{ item: m, label: m.title }]} settings={settings} />
      <StoryPanel kind="movie" id={id} nonce={nonce} readFrom={src ? { id, label: "Read it now" } : null} />
      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(360px,440px)]">
        <section className="card">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3"><h2>Subtitles</h2><Button busy={busy === "rescan"} onClick={() => run("rescan", async () => { await api.post(`/movies/${id}/rescan`); await reload(); })}>Look again</Button></div>
          <Badges item={m} onPick={(s) => setDialog({ s })} />
          <p className="mt-4 text-sm wrap-anywhere text-mute">{m.file_path}</p>
          {m.file_missing && m.from_folder && <p className="mt-2 text-bad">The video isn&apos;t in its folder any more. Check that the disk or the NAS is on.</p>}
          {m.file_missing && !m.from_folder && <p className="mt-2 text-bad">Radarr reports this file, but TransArr can't see it at that path. <Link href="/settings/connections" className="underline">Check path mapping</Link></p>}
          {!!m.requests?.length && (
            <ul className="mt-4">
              {m.requests.map((r) => (
                <li key={r.id}><Link href={`/check/${r.id}`} className="flex min-h-14 flex-wrap items-center gap-x-4 rounded-ctl hover:text-accent"><span>{lang(r.source_lang)} to {lang(r.target_lang)}</span><StatusText status={r.status} progress={r.progress} /><span className="ml-auto text-sm text-mute">{ago(r.completed_at ?? r.created_at)}</span></Link></li>
              ))}
            </ul>
          )}
        </section>
        <Auto include={m.include} delay={m.delay_hours} fallback={settings?.movie_delay_hours ?? 6}
          onInclude={(include) => void run("inc", async () => { await api.patch(`/movies/${id}`, { include }); setData((d) => d && { ...d, include }); })}
          onDelay={(h) => run("delay", async () => { await api.patch(`/movies/${id}`, h === null ? { clear_delay: true } : { delay_hours: h }); setData((d) => d && { ...d, delay_hours: h }); })} />
      </div>
      {dialog && <TranslateDialog kind="movies" item={m} title={movieTitle(m)} initial={dialog.s} onClose={() => setDialog(null)} />}
    </>
  );
}

function ShowPage({ id }: { id: number }) {
  const { data: show, error, reload, setData } = useApi<ShowDetail>(`/shows/${id}`);
  useLook(`/shows/${id}`, reload);
  const { data: settings } = useApi<Settings>("/settings");
  const { wanted } = useTarget();
  const [open, setOpen] = useState<Set<number> | null>(null);
  const [dialog, setDialog] = useState<{ e: Episode; s: Sub | null } | null>(null);
  const [nonce, setNonce] = useState(0);
  const { busy, run } = useAction();
  const listenOn = !!settings && settings.listen_mode !== "off";
  const soon = useDebounced(reload, 800);
  const patchEp = (eid: number, f: (e: Episode) => Episode) =>
    setData((d) => d && { ...d, seasons: d.seasons.map((s) => ({ ...s, episodes: s.episodes.map((e) => (e.id === eid ? f(e) : e)) })) });
  const mine = (eid: number | null) => !!show?.seasons.some((s) => s.episodes.some((e) => e.id === eid));
  useLive({
    "request.progress": (r) => { if (!r.episode_id || !mine(r.episode_id)) return; patchEp(r.episode_id, (e) => patchItem(e, r)); if (r.status !== "in_progress") { soon(); setNonce((n) => n + 1); } },
    "request.created": (r) => { if (r.episode_id) patchEp(r.episode_id, (e) => patchItem(e, r)); },
    "request.deleted": soon, reconnected: soon,
    "library.changed": (e) => { if (e.kind === "shows") soon(); },
  });
  if (error && !show) return <><PageHead title="Show" back={back} /><Problem message={error} retry={reload} /></>;
  if (!show) return <Loading />;
  // Until someone opens or closes a season, show the first one with something to do.
  const first = show.seasons.find((s) => s.missing > 0) ?? show.seasons[0];
  const opened = open ?? new Set(first ? [first.id] : []);
  const flip = (s: Season) => { const n = new Set(opened); if (!n.delete(s.id)) n.add(s.id); setOpen(n); };
  const seasonName = (s: Season) => (s.number === 0 ? "Specials" : `Season ${s.number}`);
  const epTitle = (e: Episode) => `${show.title} S${String(e.season_number).padStart(2, "0")}E${String(e.episode_number).padStart(2, "0")}`;
  const reader = show.seasons.filter((s) => s.number > 0).flatMap((s) => s.episodes).filter((e) => e.source).sort((a, b) => a.season_number - b.season_number || a.episode_number - b.episode_number)[0];
  return (
    <>
      <Head title={show.title} poster={show.poster_url} sub={`${show.year ? `${show.year}, ` : ""}${plural(show.episodes, "episode")}. ${show.missing ? `${show.missing} ${show.missing === 1 ? "needs" : "need"} ${wanted}.` : "Nothing is missing."}`}>
        {show.missing > 0 && <Button variant="primary" className="min-h-[60px] text-lg" onClick={() => translate({ shows: [id] })}>Translate {plural(show.missing, "episode")}</Button>}
        {show.from_folder && <Correct kind="show" id={id} title={show.title} year={show.year} settings={settings} reload={reload} />}
      </Head>
      <WatchNow kind="episodes" titles={show.seasons.flatMap((s) => s.episodes).map((e) => ({ item: e, label: `S${String(e.season_number).padStart(2, "0")}E${String(e.episode_number).padStart(2, "0")}${e.title ? ` · ${e.title}` : ""}` }))} settings={settings} />
      <section className="card">
        <h2 className="mb-2">Episodes</h2>
        {show.seasons.map((s) => (
          <div key={s.id} className="py-1">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="min-w-0 flex-1">
                <button type="button" aria-expanded={opened.has(s.id)} onClick={() => flip(s)} className="flex min-h-14 w-full items-center gap-2.5 rounded-ctl text-left text-lg font-medium hover:text-accent">
                  <Icon name={opened.has(s.id) ? "down" : "next"} size={18} />
                  <span className="flex min-w-0 flex-wrap items-baseline gap-x-2.5">
                    <span className="whitespace-nowrap">{seasonName(s)}</span>
                    <span className="num text-base font-normal whitespace-nowrap text-mute">{s.missing ? <>{s.missing}<span className="max-sm:hidden"> of {s.episodes.length}</span> missing</> : plural(s.episodes.length, "episode")}</span>
                  </span>
                </button>
              </h3>
              {s.missing > 0 && <Button onClick={() => translate({ seasons: [s.id] })}><span>Translate<span className="hidden sm:inline"> season</span></span></Button>}
              <Toggle label={`Include ${seasonName(s)}`} checked={s.include} onChange={(include) => void run("inc", async () => { await api.patch(`/seasons/${s.id}`, { include }); setData((d) => d && { ...d, seasons: d.seasons.map((x) => (x.id === s.id ? { ...x, include } : x)) }); })} />
            </div>
            {opened.has(s.id) && (
              <ul className="pb-2">
                {s.episodes.map((e) => (
                  <li key={e.id} className={`flex min-h-15 items-center gap-3 py-1.5 max-sm:grid max-sm:grid-cols-[1.75rem_minmax(0,1fr)_auto_auto] max-sm:gap-y-0 max-sm:py-2.5 ${show.include && s.include && e.include ? "" : "[&_.dim]:opacity-55"}`}>
                    <span className="dim num w-7 shrink-0 text-right text-mute">{e.episode_number}</span>
                    <div className="min-w-0 flex-1 gap-4 max-sm:contents lg:flex lg:items-center">
                      <span className="dim mb-1 block break-words lg:mb-0 lg:w-[34%] lg:shrink-0" title={e.file_path ?? undefined}>{e.title ?? "Untitled"}</span>
                      <div className="min-w-0 max-sm:col-span-3 max-sm:col-start-2 max-sm:row-start-2"><Badges item={e} onPick={(sub) => setDialog({ e, s: sub })} /></div>
                    </div>
                    {wants(e) && !e.source && e.file_path && listenOn && <Button aria-label={`Make subtitles for ${epTitle(e)} from the sound`} className="max-sm:min-h-11 max-sm:px-3.5" busy={busy === `listen${e.id}`} onClick={() => run(`listen${e.id}`, () => listen(`/episodes/${e.id}/translate`, reload))}>From the sound</Button>}
                    {wants(e) && e.source && <Button aria-label={`Translate ${epTitle(e)}`} className="max-sm:min-h-11 max-sm:px-3.5" onClick={() => (Object.values(e.targets).some((t) => t.state === "invalid" || t.state === "forced_only") ? setDialog({ e, s: null }) : translate({ episodes: [e.id] }))}>Translate</Button>}
                    {!wants(e) && e.source && !e.file_missing && !Object.values(e.targets).some((t) => isActive(t.request?.status)) && <Button variant="ghost" aria-label={`Translate ${epTitle(e)} again`} className="max-sm:min-h-11 max-sm:px-3.5" onClick={() => setDialog({ e, s: null })}><span className="hidden sm:inline">Translate again</span><span className="sm:hidden">Again</span></Button>}
                    <Toggle label={`Include episode ${e.episode_number}`} checked={e.include} onChange={(include) => void run("inc", async () => { await api.patch(`/episodes/${e.id}`, { include }); patchEp(e.id, (x) => ({ ...x, include })); })} />
                  </li>
                ))}
              </ul>
            )}
          </div>
        ))}
        {!show.seasons.length && <p className="text-mute">No episodes yet. They show up after the next sync.</p>}
      </section>
      <Arrivals showId={id} />
      <StoryPanel kind="show" id={id} nonce={nonce} readFrom={reader ? { id: reader.id, label: `Read season ${reader.season_number}, episode ${reader.episode_number}` } : null} />
      <div className="max-w-2xl">
        <Auto include={show.include} delay={show.delay_hours} fallback={settings?.show_delay_hours ?? 6}
          onInclude={(include) => void run("inc", async () => { await api.patch(`/shows/${id}`, { include }); setData((d) => d && { ...d, include }); })}
          onDelay={(h) => run("delay", async () => { await api.patch(`/shows/${id}`, h === null ? { clear_delay: true } : { delay_hours: h }); setData((d) => d && { ...d, delay_hours: h }); })} />
      </div>
      {dialog && <TranslateDialog kind="episodes" item={dialog.e} title={epTitle(dialog.e)} initial={dialog.s} onClose={() => setDialog(null)} />}
    </>
  );
}
