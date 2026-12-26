import { useEffect, useState, type ReactNode } from "react";
import { Button, Chips, Icon, Labeled, Loading, Modal, Problem, Spinner, useAction, useUi } from "../components/ui";
import { api, errText, useApi, type FolderKind, type FolderList, type FolderPreview, type MediaFolder, type TmdbHit, type UnknownFile } from "../lib/api";
import { ago, count, plural } from "../lib/format";
import { useDebounced, useLive } from "../lib/live";
import { readShare } from "../lib/share";
import { copyText } from "./Connections";
import { HELP } from "./help";
import { Card, ScheduleRow, useSettings } from "./store";

const KINDS: { value: FolderKind; label: string }[] = [{ value: "movies", label: "Movies" }, { value: "shows", label: "TV shows" }, { value: "mixed", label: "Both" }];
const settingsChanged = () => window.dispatchEvent(new Event("transarr:settings")); // the side menu and the library know there is a folder now

/** The folders and what the last look found; follows along while TransArr looks. */
export function useFolders() {
  const r = useApi<FolderList>("/folders");
  const soon = useDebounced(r.reload, 300);
  useLive({ "folders.changed": soon, "task.state": (e) => { if (e.name === "folders_sync") soon(); }, reconnected: soon });
  return r;
}

const found = (f: { movies: number; shows: number; episodes: number }) =>
  [f.movies && plural(f.movies, "movie"), f.episodes && `${plural(f.episodes, "episode")} of ${plural(f.shows, "show")}`].filter(Boolean).join(" and ");

// ---------------------------------------------------------------- adding a folder
interface Browse { path: string | null; parent: string | null; top?: boolean; folders: { name: string; path: string }[] }

function AddFolder({ taken, onClose, onAdded, onShare }: { taken: string[]; onClose: () => void; onAdded: () => Promise<unknown>; onShare: () => void }) {
  const [at, setAt] = useState<string | null>(null);
  const { data, error, reload } = useApi<Browse>(`/folders/browse${at ? `?path=${encodeURIComponent(at)}` : ""}`);
  const [kind, setKind] = useState<FolderKind>("movies");
  const [preview, setPreview] = useState<FolderPreview | null>(null);
  const { busy, run } = useAction();
  const here = data?.path ?? null;
  const has = !!here && taken.includes(here);
  if (preview) {
    const nothing = !preview.movie_count && !preview.episode_count;
    return (
      <Modal title="This is what's in it" onClose={onClose} footer={<>
        <Button onClick={() => setPreview(null)}>Back</Button>
        <Button variant="primary" busy={busy === "add"} onClick={() => run("add", async () => { await api.post("/folders", { path: preview.path, kind: preview.kind }); settingsChanged(); await onAdded(); onClose(); })}>Add this folder</Button>
      </>}>
        <div className="grid gap-4">
          <p className="wrap-anywhere text-mute">{preview.path}</p>
          <p className="text-lg">{nothing ? "No movies or shows were found." : `${found({ movies: preview.movie_count, shows: preview.show_count, episodes: preview.episode_count })}.`} Nothing has been added yet.</p>
          {!preview.can_write && <Note tone="warn">TransArr can read this folder but not write to it. It saves subtitles next to your videos, so allow writing before you translate.</Note>}
          {preview.elsewhere > 0 && <Note>{plural(preview.elsewhere, "video")} {preview.elsewhere === 1 ? "is" : "are"} already in your library through Radarr or Sonarr, and won&apos;t show up twice.</Note>}
          {preview.unknown_count > 0 && <Note tone="warn">{plural(preview.unknown_count, "file")} without a clear name. You can type what {preview.unknown_count === 1 ? "it is" : "they are"} after adding the folder.</Note>}
          {preview.shows.length > 0 && <Names title="Shows" rows={preview.shows.map((x) => [named(x), `${plural(x.seasons, "season")}, ${plural(x.episodes, "episode")}`])} />}
          {preview.movies.length > 0 && <Names title="Movies" rows={preview.movies.map((x) => [named(x), ""])} />}
          {preview.unknown.length > 0 && <Names title="Not clear" rows={preview.unknown.map((x) => [x.name, ""])} />}
        </div>
      </Modal>
    );
  }
  return (
    <Modal title="Add a folder" onClose={onClose} footer={<>
      <Button onClick={onClose}>Cancel</Button>
      <Button variant="primary" busy={busy === "look"} disabled={!here || has} onClick={() => run("look", async () => setPreview(await api.post<FolderPreview>("/folders/preview", { path: here, kind })))}>Show what&apos;s in it</Button>
    </>}>
      <div className="grid gap-5">
        <div>
          <p className="mb-2 font-medium">What does it hold?</p>
          <Chips label="What does it hold?" value={kind} onChange={setKind} options={KINDS} />
        </div>
        <div>
          <p className="mb-2 font-medium">Which folder?</p>
          {error && <Problem message={error} retry={at ? () => setAt(null) : reload} />}
          {!data && !error && <Loading />}
          {data && (
            <div className="rounded-ctl bg-s2 p-2">
              <div className="flex min-h-12 items-center gap-1">
                {(data.parent || (here && !data.top)) && <Button variant="ghost" icon="back" aria-label="One folder up" onClick={() => setAt(data.parent)} />}
                <span className="min-w-0 flex-1 px-2 font-medium wrap-anywhere">{here ?? "Folders TransArr can see"}</span>
              </div>
              <ul className="max-h-64 overflow-y-auto">
                {data.folders.map((f) => (
                  <li key={f.path}>
                    <button type="button" onClick={() => setAt(f.path)} className="press flex min-h-12 w-full items-center gap-3 rounded-chip px-3 text-left hover:bg-s3">
                      <span className="min-w-0 flex-1 wrap-anywhere">{f.name}</span><Icon name="next" size={18} className="text-mute" />
                    </button>
                  </li>
                ))}
              </ul>
              {!data.folders.length && <p className="px-2 pb-2 text-mute">{here ? "No folders inside this one." : "TransArr's container has no media folder. Mount one as /media in Docker."}</p>}
            </div>
          )}
          <p className="mt-2 text-sm text-mute">{has ? "This folder is already in the list." : here ? "The open folder is the one that is added, with everything inside it." : "Open a folder to choose it."}</p>
        </div>
        <p className="text-mute">Your videos are on a NAS or another computer, and not in this list? <button type="button" className="press min-h-11 font-medium text-accent" onClick={onShare}>Connect a share</button></p>
      </div>
    </Modal>
  );
}

const named = (x: { title: string; year: number | null }) => (x.year ? `${x.title} (${x.year})` : x.title);
const Note = ({ tone, children }: { tone?: "warn"; children: ReactNode }) => (
  <p className={`flex items-start gap-2.5 ${tone ? "text-warn" : "text-mute"}`}><Icon name={tone ? "warn" : "info"} size={18} className="mt-1" /><span className="min-w-0">{children}</span></p>
);
const Names = ({ title, rows }: { title: string; rows: [string, string][] }) => (
  <div>
    <h3 className="mb-1 font-semibold">{title}</h3>
    <ul className="max-h-52 overflow-y-auto rounded-ctl bg-s2 px-4 py-2">
      {rows.map(([a, b], i) => <li key={i} className="flex min-h-9 flex-wrap items-center justify-between gap-x-4"><span className="min-w-0 wrap-anywhere" dir="auto">{a}</span>{b && <span className="num text-sm text-mute">{b}</span>}</li>)}
    </ul>
  </div>
);

// ---------------------------------------------------------------- a share on a NAS
function ShareHelp({ onClose }: { onClose: () => void }) {
  const [address, setAddress] = useState("");
  const { toast } = useUi();
  const r = readShare(address);
  const ok = r && "yaml" in r ? r : null;
  return (
    <Modal title="Connect a share" wide onClose={onClose}>
      <div className="grid gap-5 *:min-w-0">
        <p className="max-w-[65ch] text-mute">Docker connects the share, not TransArr. Type its address and TransArr writes the text for you. The name and password stay in Docker or Portainer: TransArr never sees them.</p>
        <Labeled label="Address of the share" error={r && "problem" in r ? r.problem : null} hint="The same address you open in File Explorer or Finder.">
          {(id) => <input id={id} className="field" autoComplete="off" spellCheck={false} placeholder="\\nas\movies" value={address} onChange={(e) => setAddress(e.target.value)} />}
        </Labeled>
        {ok && <>
          <ol className="grid max-w-[65ch] list-decimal gap-3 pl-5">
            <li>In Portainer, open the stack of TransArr. With Docker Compose, open docker-compose.yml.</li>
            <li>Add the lines below. The parts <b>services</b>, <b>transarr</b> and <b>volumes</b> are probably there already: then add only the lines under them.</li>
            <li>Add two environment variables: <b>SHARE_USER</b> and <b>SHARE_PASSWORD</b>. Use an account that may write to the share, because subtitles are saved next to the videos.</li>
            <li>Deploy the stack again. Then come back, press <b>Add a folder</b> and pick <b>{ok.name}</b>.</li>
          </ol>
          <div className="relative">
            <pre tabIndex={0} aria-label="Text for Docker" className="overflow-x-auto rounded-ctl bg-s2 p-4 pr-16 text-sm">{ok.yaml}</pre>
            <Button variant="ghost" icon="copy" aria-label="Copy the text for Docker" className="absolute! top-1.5 right-1.5" onClick={async () => { if (await copyText(ok.yaml)) toast("Copied"); else toast("Your browser blocked copying. Select the text and copy it.", { tone: "bad" }); }} />
          </div>
          <ul className="grid max-w-[65ch] list-disc gap-1 pl-5 text-sm text-mute">
            <li>A stack that comes from GitHub can&apos;t be edited in Portainer. Then connect the share on the server that runs Docker, and set MEDIA_PATH to that folder.</li>
            <li>A password with a comma doesn&apos;t work here. Give the share an account with another password.</li>
            <li>Docker remembers the first name and password. If you change them later, stop the stack, remove the volume whose name ends in share-{ok.name} and deploy again. That removes only the connection, not your files.</li>
            {!/^\d+(\.\d+){3}$/.test(ok.host) && <li>If the share isn&apos;t found, use the IP address of the NAS instead of its name.</li>}
          </ul>
        </>}
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------- names that weren't clear
const ASK: Record<UnknownFile["needs"], string> = {
  movie: "Which movie is it?", show: "Which show is it?", episode: "Which season and episode is it?", kind: "What is it?",
};

function NameForm({ file, kind, onDone }: { file: UnknownFile; kind: FolderKind; onDone: () => void }) {
  const [is, setIs] = useState<"movie" | "episode">(kind === "shows" || (kind === "mixed" && file.needs !== "movie") ? "episode" : "movie");
  const [d, setD] = useState({ title: "", year: "", season: "1", episode: "" });
  const [whole, setWhole] = useState(file.needs === "show");
  const { busy, run } = useAction();
  const known = file.needs === "show"; // the name has the numbers, only the show is missing
  const num = (v: string) => (v.trim() ? Number(v) : null);
  const ready = d.title.trim() && (is === "movie" || known || (d.season.trim() && d.episode.trim()));
  const field = (k: keyof typeof d, label: string, numeric = true) => (
    <Labeled label={label}>{(id) => <input id={id} className="field" dir="auto" inputMode={numeric ? "numeric" : undefined} type={numeric ? "number" : "text"} min={numeric ? 0 : undefined} value={d[k]} onChange={(e) => setD({ ...d, [k]: e.target.value })} />}</Labeled>
  );
  return (
    <form className="grid gap-4 px-3 pt-2 pb-5" onSubmit={(e) => {
      e.preventDefault();
      void run("save", async () => {
        await api.post("/folders/names", { path: file.path, whole_folder: is === "episode" && known && whole, kind: is, title: d.title, year: num(d.year), season: is === "episode" && !known ? num(d.season) : null, episode: is === "episode" && !known ? num(d.episode) : null });
        onDone();
      });
    }}>
      <p className="text-mute">{file.why}</p>
      {kind === "mixed" && <Chips label="What is it?" value={is} onChange={setIs} options={[{ value: "movie", label: "A movie" }, { value: "episode", label: "An episode" }]} />}
      <div className="grid gap-4 sm:grid-cols-[1fr_8rem]">{field("title", is === "movie" ? "Movie" : "Show", false)}{field("year", "Year")}</div>
      {is === "episode" && !known && <div className="grid grid-cols-2 gap-4 sm:max-w-xs">{field("season", "Season")}{field("episode", "Episode")}</div>}
      {is === "episode" && known && <label className="flex min-h-12 cursor-pointer items-center gap-3"><input type="checkbox" className="box" checked={whole} onChange={(e) => setWhole(e.target.checked)} /><span>All files in this folder are from this show</span></label>}
      <div className="flex flex-wrap gap-2.5">
        <Button type="submit" variant="primary" busy={busy === "save"} disabled={!ready}>Save</Button>
        <Button variant="ghost" busy={busy === "out"} onClick={() => run("out", async () => { await api.post("/folders/leave-out", { paths: [file.path] }); onDone(); })}>Leave this file out</Button>
      </div>
    </form>
  );
}

function Unknown({ folder, onClose }: { folder: MediaFolder; onClose: () => void }) {
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => { if (!folder.unknown.length) onClose(); }, [folder.unknown.length, onClose]);
  return (
    <Modal title="Names that aren't clear" wide onClose={onClose}>
      <p className="mb-4 max-w-[65ch] text-mute">TransArr couldn&apos;t tell what these are. Type it once and it&apos;s remembered. The files keep their names.</p>
      <ul className="grid gap-1">
        {folder.unknown.map((f) => (
          <li key={f.path}>
            <button type="button" aria-expanded={open === f.path} onClick={() => setOpen(open === f.path ? null : f.path)} className="press flex min-h-14 w-full items-center gap-3 rounded-ctl px-3 text-left hover:bg-s2">
              <Icon name={open === f.path ? "down" : "next"} size={18} className="text-mute" />
              <span className="min-w-0 flex-1"><span className="block wrap-anywhere" dir="auto">{f.name}</span><span className="block text-sm text-mute">{ASK[f.needs]}</span></span>
            </button>
            {open === f.path && <NameForm file={f} kind={folder.kind} onDone={() => setOpen(null)} />}
          </li>
        ))}
      </ul>
      {folder.unknown_count > folder.unknown.length && <p className="mt-3 text-mute">And {count(folder.unknown_count - folder.unknown.length)} more. They show up here as you go.</p>}
    </Modal>
  );
}

// ---------------------------------------------------------------- the card
function Row({ f, looking, onNames, onChange }: { f: MediaFolder; looking: boolean; onNames: () => void; onChange: () => Promise<unknown> }) {
  const { busy, run } = useAction();
  const { ask, toast } = useUi();
  const titles = f.movies + f.episodes;
  return (
    <li className="rounded-ctl bg-s2 p-4">
      <div className="flex flex-wrap items-center gap-3">
        <span className="min-w-0 flex-1 basis-56">
          <span className="block font-medium wrap-anywhere">{f.path}</span>
          <span className="block text-sm text-mute">{!f.looked_at ? (looking ? "Looking what's in it" : f.error ? "" : "Not looked at yet") : `${found(f) || "Nothing found"}, looked ${ago(f.looked_at)}`}</span>
        </span>
        <select aria-label={`What ${f.path} holds`} className="field min-h-12! w-auto!" value={f.kind} disabled={!!busy} onChange={(e) => void run("kind", async () => { await api.patch(`/folders/${f.id}`, { kind: e.target.value }); await onChange(); })}>
          {KINDS.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
        </select>
        <Button variant="ghost" icon="trash" aria-label={`Remove ${f.path}`} busy={busy === "del"} onClick={async () => {
          if (await ask({ title: "Remove this folder from TransArr?", body: `${titles ? `Its ${plural(titles, "title")} leave your library here. ` : ""}Your videos and subtitles stay on the disk.`, confirm: "Remove", danger: true }))
            await run("del", async () => { await api.del(`/folders/${f.id}`); settingsChanged(); await onChange(); toast("Folder removed. Your files are still there."); });
        }} />
      </div>
      {f.error && <p role="alert" className="mt-2 text-warn">{f.error} {f.looked_at ? "Its titles stay in your library until TransArr can read it again." : ""}</p>}
      {f.waiting > 0 && <p className="mt-2 text-mute">{plural(f.waiting, "file")} still being copied. {f.waiting === 1 ? "It shows" : "They show"} up when that&apos;s done.</p>}
      {f.elsewhere > 0 && <p className="mt-2 text-mute">{plural(f.elsewhere, "video")} in it {f.elsewhere === 1 ? "comes" : "come"} through Radarr or Sonarr.</p>}
      {f.unknown_count > 0 && <div className="mt-3 flex flex-wrap items-center gap-3"><span className="flex items-center gap-2 text-warn"><Icon name="warn" size={18} />{plural(f.unknown_count, "file")} without a clear name</span><Button className="bg-s3!" onClick={onNames}>Name {f.unknown_count === 1 ? "it" : "them"}</Button></div>}
      {f.left_out > 0 && <p className="mt-2 text-sm text-mute">{plural(f.left_out, "file")} left out by you. <button type="button" className="press min-h-11 font-medium text-accent" onClick={() => void run("back", async () => { await api.post("/folders/take-back"); await onChange(); })}>Show {f.left_out === 1 ? "it" : "them"} again</button></p>}
    </li>
  );
}

export function FoldersCard({ first }: { first?: boolean }) {
  const { data, error, reload } = useFolders();
  const [win, setWin] = useState<"add" | "share" | null>(null);
  const [names, setNames] = useState<number | null>(null);
  const { busy, run } = useAction();
  const folders = data?.folders ?? [];
  const naming = folders.find((f) => f.id === names);
  return (
    <Card title="Media folders" help={HELP.folders} sub="For movies and shows that don't come from Radarr or Sonarr. TransArr reads the titles from the names of your files.">
      {error && <Problem message={error} retry={reload} />}
      {!data && !error && <Loading />}
      {folders.length > 0 && <ul className="grid gap-2.5">{folders.map((f) => <Row key={f.id} f={f} looking={!!data?.looking} onNames={() => setNames(f.id)} onChange={reload} />)}</ul>}
      <div className="flex flex-wrap items-center gap-2.5">
        <Button variant={first && !folders.length ? "primary" : "soft"} icon="plus" onClick={() => setWin("add")}>Add a folder</Button>
        {folders.length > 0 && <Button icon="refresh" busy={data?.looking || busy === "look"} onClick={() => run("look", async () => { await api.post("/tasks/folders_sync/run"); await reload(); })}>{data?.looking ? "Looking" : "Look now"}</Button>}
        <Button variant="ghost" onClick={() => setWin("share")}>Connect a share</Button>
      </div>
      {folders.length > 0 && <ScheduleRow k="folders_schedule" label="Look for new files" manual="Only when I press Look now" />}
      {win === "add" && <AddFolder taken={folders.map((f) => f.path)} onClose={() => setWin(null)} onAdded={reload} onShare={() => setWin("share")} />}
      {win === "share" && <ShareHelp onClose={() => setWin(null)} />}
      {naming && <Unknown key={naming.id} folder={naming} onClose={() => setNames(null)} />}
    </Card>
  );
}

// ---------------------------------------------------------------- posters
/** TMDB asks for its own logo, unchanged, wherever its pictures are used. */
export const TmdbLogo = () => (
  <a href="https://www.themoviedb.org" target="_blank" rel="noreferrer" className="inline-flex min-h-11 items-center"><img src="https://www.themoviedb.org/assets/v4/logos/v2/blue_short-8e7b30f73a4020692ccca9c88bafe5dcb6f8a62a4c6bc55cd9ba82bb2cd95f6c.svg" alt="TMDB" loading="lazy" className="h-4 w-auto" /></a>
);

export function TmdbCard() {
  const { s, save, reload } = useSettings();
  const [key, setKey] = useState("");
  const [bad, setBad] = useState<string | null>(null);
  const { busy, run } = useAction();
  const on = s.tmdb_api_key.set;
  const connect = () => run("save", async () => {
    setBad(null);
    try {
      const r = await api.post<{ ok: boolean; error?: string }>("/folders/tmdb", { api_key: key.trim() });
      if (!r.ok) return setBad(/unauthori[sz]ed|\b401\b/i.test(r.error ?? "") ? "TMDB didn't accept this key. Copy it again." : "TMDB didn't answer. Check that this server has internet, then try again.");
      setKey("");
      await reload();
    } catch (e) { setBad(errText(e)); }
  });
  return (
    <Card title="Posters" badge={<span className="ml-2"><TmdbLogo /></span>} help={HELP.tmdb} sub="Optional. Posters and proper titles for your media folders, from The Movie Database (TMDB). Without a key they come from Plex, Jellyfin or Emby, if you connected one."
      action={on && <span className="flex min-h-8 items-center gap-1.5 text-sm text-ok"><Icon name="check" size={16} />Connected</span>}>
      <form className="grid gap-4" onSubmit={(e) => { e.preventDefault(); void connect(); }}>
        <Labeled label="TMDB API key" error={bad} hint={<>Free, with an account at TMDB. <a href="https://www.themoviedb.org/settings/api" target="_blank" rel="noreferrer" className="text-accent underline underline-offset-4">Open the page with your key</a></>}>
          {(id) => <input id={id} type="password" className="field" autoComplete="new-password" spellCheck={false} placeholder={on ? `Saved (${s.tmdb_api_key.masked})` : ""} value={key} onChange={(e) => setKey(e.target.value)} />}
        </Labeled>
        <div className="flex flex-wrap gap-2.5">
          <Button type="submit" variant={on ? "soft" : "primary"} busy={busy === "save"} disabled={key.trim().length < 8}>Test and save</Button>
          {on && <Button variant="ghost" onClick={() => void save({ tmdb_api_key: "" })}>Disconnect</Button>}
        </div>
      </form>
    </Card>
  );
}

// ---------------------------------------------------------------- a title that was read wrong
export function RenameTitle({ kind, id, title, year, canSearch, onClose, onDone }: { kind: "movie" | "show"; id: number; title: string; year: number | null; canSearch: boolean; onClose: () => void; onDone: (joins: boolean) => void }) {
  const [d, setD] = useState({ title, year: year ? String(year) : "" });
  const [hits, setHits] = useState<TmdbHit[] | null>(null);
  const { busy, run } = useAction();
  const y = d.year.trim() ? Number(d.year) : null;
  const save = (t: string, yr: number | null, tmdb_id: number | null) => run(tmdb_id ? `t${tmdb_id}` : "save", async () => {
    const r = await api.post<{ joins: boolean }>("/folders/rename", { [`${kind}_id`]: id, title: t, year: yr, tmdb_id });
    onDone(r.joins);
  });
  return (
    <Modal title="Correct the title" onClose={onClose}>
      <form className="grid gap-4" onSubmit={(e) => { e.preventDefault(); void save(d.title, y, null); }}>
        <p className="text-mute">TransArr read this from the file&apos;s name. {kind === "show" ? "New episodes follow your correction." : ""} The files keep their names.</p>
        <div className="grid gap-4 sm:grid-cols-[1fr_8rem]">
          <Labeled label="Title">{(i) => <input id={i} className="field" dir="auto" value={d.title} onChange={(e) => setD({ ...d, title: e.target.value })} />}</Labeled>
          <Labeled label="Year">{(i) => <input id={i} type="number" inputMode="numeric" min={1880} max={2100} className="field" value={d.year} onChange={(e) => setD({ ...d, year: e.target.value })} />}</Labeled>
        </div>
        <div className="flex flex-wrap gap-2.5">
          {canSearch && <Button variant="primary" icon="search" busy={busy === "find"} disabled={!d.title.trim()} onClick={() => run("find", async () => setHits(await api.get<TmdbHit[]>(`/folders/tmdb/search?kind=${kind}&title=${encodeURIComponent(d.title)}${y ? `&year=${y}` : ""}`)))}>Find it on TMDB</Button>}
          <Button type="submit" variant={canSearch ? "soft" : "primary"} busy={busy === "save"} disabled={!d.title.trim()}>Save as typed</Button>
        </div>
      </form>
      {hits && (hits.length ? (
        <ul className="mt-5 grid gap-1">
          {hits.map((h) => (
            <li key={h.tmdb_id}>
              <button type="button" disabled={!!busy} onClick={() => void save(h.title, h.year, h.tmdb_id)} className="press flex min-h-16 w-full items-center gap-4 rounded-ctl p-2 text-left hover:bg-s2">
                <span className="block h-[51px] w-[34px] shrink-0 overflow-hidden rounded-chip bg-s3">{h.poster_url && <img src={h.poster_url.replace("/original/", "/w92/")} alt="" loading="lazy" className="h-full w-full object-cover" />}</span>
                <span className="min-w-0 flex-1"><span className="block font-medium">{h.title}</span><span className="num text-sm text-mute">{h.year ?? "Year unknown"}</span></span>
                {busy === `t${h.tmdb_id}` && <Spinner />}
              </button>
            </li>
          ))}
        </ul>
      ) : <p role="status" className="mt-5 text-mute">TMDB found nothing. Try fewer words, or leave the year out.</p>)}
    </Modal>
  );
}
