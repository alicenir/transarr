import { useEffect, useRef, useState } from "react";
import { Button, Icon, Labeled, useAction, useUi } from "../components/ui";
import { api, errText, useApi, type Detected, type Mapping } from "../lib/api";
import { plural } from "../lib/format";
import { Card, SwitchRow, useSettings } from "./store";
import { HELP } from "./help";

const KEY = { label: "API key", hint: (name: string) => `In ${name}: Settings, General.` };
const APPS = {
  radarr: { name: "Radarr", port: 7878, what: "Your movies.", key: KEY },
  sonarr: { name: "Sonarr", port: 8989, what: "Your TV shows.", key: KEY },
  bazarr: { name: "Bazarr", port: 6767, what: "Optional. Told to rescan after a subtitle is written.", key: KEY },
  plex: { name: "Plex", port: 32400, what: "Optional. Looks at the title again after a subtitle is written, so it shows up right away.",
    key: { label: "Plex token", hint: () => "In Plex, open any movie, choose Get Info, then View XML. The token is at the end of the address, after X-Plex-Token=." } },
  jellyfin: { name: "Jellyfin", port: 8096, what: "Optional, also for Emby. Looks at the title again after a subtitle is written, so it shows up right away.",
    key: { label: "API key", hint: () => "In Jellyfin: Dashboard, API Keys, then +." } },
  overseerr: { name: "Overseerr", port: 5055, what: "Optional, also for Jellyseerr. Titles people asked for are translated first, when Watching next first is on.",
    key: { label: "API key", hint: () => "In Overseerr or Jellyseerr: Settings, General, API Key." } },
} as const;
type App = keyof typeof APPS;
/** The page in each app that shows its key, where the address is the same in every version. */
const KEY_PAGE: Partial<Record<App, string>> = { radarr: "/settings/general", sonarr: "/settings/general", bazarr: "/settings/general", overseerr: "/settings/main" };
const DOCKER_HOST = "host.docker.internal"; // this computer, seen from inside the container
const withScheme = (url: string) => { const u = url.trim().replace(/\/+$/, ""); return /^https?:\/\//.test(u) ? u : `http://${u}`; };
/** Most people run these apps on one server, so the address that opened TransArr is a good first guess. */
function nearby(port: number) {
  const h = location.hostname;
  if (h === "localhost" || h.startsWith("127.")) return `http://${DOCKER_HOST}:${port}`;
  return /^\d{1,3}(\.\d{1,3}){3}$/.test(h) ? `http://${h}:${port}` : "";
}
/** The key's page as this browser can open it; null for a container name, which only works inside Docker. */
function keyPage(app: App, url: string) {
  if (!KEY_PAGE[app] || !url.trim()) return null;
  try {
    const u = new URL(withScheme(url));
    if (u.hostname === DOCKER_HOST) u.hostname = location.hostname;
    return u.hostname.includes(".") || u.hostname === "localhost" ? u.href.replace(/\/+$/, "") + KEY_PAGE[app] : null;
  } catch { return null; }
}
interface TestResult { ok: boolean; version?: string; app?: string; error?: string; libraries?: string[] }

/** Turn a client error into something to act on. */
function explain(name: string, e?: string) {
  if (!e) return "Connection failed.";
  if (/unauthori[sz]ed|\b401\b/i.test(e)) return `${name} didn't accept this API key.`;
  if (/ConnectError|connection|timed? ?out|getaddrinfo|refused/i.test(e)) return `Can't reach ${name} at this address. Check the address and port.`;
  if (/\b404\b|not found/i.test(e)) return `Something answered, but it isn't ${name}. Check the port and any URL base.`;
  return e;
}

/** `guess` fills in the usual address when there is none yet. */
export function ArrCard({ app, guess }: { app: App; guess?: boolean }) {
  const { s, save } = useSettings();
  const { name, port, what, key: keyText } = APPS[app];
  const secret = s[`${app}_api_key`];
  const savedUrl = s[`${app}_url`];
  const [url, setUrl] = useState(savedUrl || (guess ? nearby(port) : ""));
  const page = keyPage(app, url);
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<TestResult | null>(null);
  const connected = !!savedUrl && secret.set;

  const connect = async () => {
    setBusy(true);
    setResult(null);
    try {
      const full = withScheme(url);
      const r = await api.post<TestResult>("/connections/test", { kind: app, url: full, api_key: key.trim() || null });
      if (r.ok && r.app && r.app.toLowerCase() !== app) Object.assign(r, { ok: false, error: `This is the address of ${r.app}, not ${name}.` });
      setResult(r);
      if (r.ok && (await save({ [`${app}_url`]: full, ...(key.trim() && { [`${app}_api_key`]: key.trim() }) }))) {
        setUrl(full);
        setKey("");
      }
    } catch (e) {
      setResult({ ok: false, error: errText(e) });
    } finally {
      setBusy(false);
    }
  };
  const disconnect = async () => {
    if (await save({ [`${app}_url`]: "", [`${app}_api_key`]: "" })) { setUrl(""); setKey(""); setResult(null); }
  };
  return (
    <Card title={name} help={HELP[app]} sub={what} action={connected && result?.ok !== false && <span className="flex min-h-8 items-center gap-1.5 text-sm text-ok"><Icon name="check" size={16} />Connected</span>}>
      <form className="grid gap-4" onSubmit={(e) => { e.preventDefault(); void connect(); }}>
        <div className="grid gap-4 md:grid-cols-2">
          <Labeled label="Address" hint={guess && !savedUrl && url && url === nearby(port) ? "The usual address, filled in for you. Change it if yours is different." : undefined}>
            {(id) => <input id={id} className="field" inputMode="url" autoComplete="off" spellCheck={false} placeholder={`http://192.168.1.10:${port}`} value={url} onChange={(e) => setUrl(e.target.value)} />}
          </Labeled>
          <Labeled label={keyText.label} hint={<>{keyText.hint(name)}{page && <> <a href={page} target="_blank" rel="noreferrer" className="text-accent underline underline-offset-4">Open that page</a></>}</>}>
            {(id) => <input id={id} type="password" className="field" autoComplete="new-password" spellCheck={false} placeholder={secret.set ? `Saved (${secret.masked})` : ""} value={key} onChange={(e) => setKey(e.target.value)} />}
          </Labeled>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" variant={connected ? "soft" : "primary"} busy={busy} disabled={!url.trim() || (!key.trim() && !secret.set)}>{connected ? "Test and save" : `Connect ${name}`}</Button>
          {connected && <Button variant="ghost" onClick={disconnect}>Disconnect</Button>}
          {result && (result.ok
            ? <span role="status" className="flex items-center gap-1.5 text-ok"><Icon name="check" size={16} />Connected{result.version && `, version ${result.version}`}{result.libraries && (result.libraries.length ? `. Libraries: ${result.libraries.join(", ")}` : ". No movie or TV libraries found.")}</span>
            : <span role="alert" className="min-w-0 break-words text-bad">{explain(name, result.error)}</span>)}
        </div>
      </form>
    </Card>
  );
}

/** `auto` looks at the folders right away and saves what it finds: the match comes from real files, and it can be deleted here. */
export function PathMappingCard({ auto }: { auto?: boolean }) {
  const { data, reload } = useApi<Mapping[]>("/path-mappings");
  const [found, setFound] = useState<Detected | null>(null);
  const [draft, setDraft] = useState({ remote_prefix: "", local_prefix: "" });
  const { busy, run } = useAction();
  const { toast } = useUi();
  const add = (m: { remote_prefix: string; local_prefix: string }) => api.post("/path-mappings", m);
  const detect = () => run("detect", async () => setFound(await api.post<Detected>("/path-mappings/detect")));
  const once = useRef(false);
  useEffect(() => {
    if (!auto || !data || once.current) return;
    once.current = true;
    void run("detect", async () => {
      const r = await api.post<Detected>("/path-mappings/detect");
      const add_ = r.proposals.filter((p) => !p.identity && !data.some((m) => m.remote_prefix === p.remote_prefix));
      for (const p of add_) await add({ remote_prefix: p.remote_prefix, local_prefix: p.local_prefix });
      if (add_.length) await reload();
      setFound(r);
    });
  }, [auto, data, run, reload]);
  const fresh = found?.proposals.filter((p) => !p.identity && !data?.some((m) => m.remote_prefix === p.remote_prefix && m.local_prefix === p.local_prefix)) ?? [];
  const same = found?.proposals.filter((p) => p.identity) ?? [];
  return (
    <Card title={auto ? "Your folders" : "Path mapping"} help={HELP.mapping} sub={auto ? "TransArr checks that it can find the videos Radarr and Sonarr know about." : "Radarr and Sonarr may see your files under a different folder than TransArr does. Detect compares real files on both sides."}
      action={<Button busy={busy === "detect"} onClick={detect}>{auto ? "Check again" : "Detect automatically"}</Button>}>
      {found && (
        <div role="status" className="grid gap-3 rounded-ctl bg-s2 p-4">
          {found.errors.map((e) => <p key={e} className="break-words text-bad">{e}</p>)}
          {same.map((p) => <p key={p.remote_prefix} className="flex items-center gap-2"><Icon name="check" size={16} className="text-ok" /><span className="wrap-anywhere">{p.remote_prefix} is the same on both sides, no mapping needed.</span></p>)}
          {fresh.map((p) => <p key={p.remote_prefix} className="wrap-anywhere">{p.remote_prefix} → {p.local_prefix} <span className="num text-mute">({plural(p.matched, "file")} matched)</span></p>)}
          {auto && found.proposals.length > 0 && !fresh.length && <p className="flex items-center gap-2 text-ok"><Icon name="check" size={16} />TransArr can find your videos.</p>}
          {auto && !found.proposals.length && found.unmatched.length > 0 && <p className="text-warn">TransArr can't find your videos. Check that your media folder is mounted as /media in TransArr's container.</p>}
          {fresh.length > 0 && (
            <div>
              <Button variant="primary" busy={busy === "use"} onClick={() => run("use", async () => {
                for (const p of fresh) await add({ remote_prefix: p.remote_prefix, local_prefix: p.local_prefix });
                await reload();
                setFound(null);
                toast("Path mapping saved. It applies from the next library sync.");
              })}>Use {fresh.length === 1 ? "this mapping" : "these mappings"}</Button>
            </div>
          )}
          {found.unmatched.length > 0 && <p className="text-sm wrap-anywhere text-warn">Couldn't find {plural(found.unmatched.length, "sampled file")}, for example {found.unmatched[0].remote_path}</p>}
          {!found.errors.length && !found.proposals.length && !found.unmatched.length && <p className="text-mute">No files to compare yet. Connect Radarr or Sonarr first.</p>}
        </div>
      )}
      {!!data?.length && (
        <ul className="grid gap-1">
          {data.map((m) => (
            <li key={m.id} className="flex items-center gap-3">
              <span className="min-w-0 flex-1 wrap-anywhere">{m.remote_prefix} → {m.local_prefix}</span>
              <Button variant="ghost" icon="trash" aria-label={`Delete mapping for ${m.remote_prefix}`} onClick={() => run("del", async () => { await api.del(`/path-mappings/${m.id}`); await reload(); })} />
            </li>
          ))}
        </ul>
      )}
      <details>
        <summary className="inline-flex min-h-11 items-center text-mute hover:text-text">Add a mapping by hand</summary>
        <form className="mt-2 grid items-end gap-3 md:grid-cols-[1fr_1fr_auto]" onSubmit={(e) => {
          e.preventDefault();
          void run("add", async () => { await add(draft); setDraft({ remote_prefix: "", local_prefix: "" }); await reload(); });
        }}>
          <Labeled label="Folder in Radarr or Sonarr">{(id) => <input id={id} className="field" placeholder="/data/movies" value={draft.remote_prefix} onChange={(e) => setDraft({ ...draft, remote_prefix: e.target.value })} />}</Labeled>
          <Labeled label="Same folder in TransArr">{(id) => <input id={id} className="field" placeholder="/media/movies" value={draft.local_prefix} onChange={(e) => setDraft({ ...draft, local_prefix: e.target.value })} />}</Labeled>
          <Button type="submit" busy={busy === "add"} disabled={!draft.remote_prefix.trim() || !draft.local_prefix.trim()}>Add mapping</Button>
        </form>
      </details>
    </Card>
  );
}

export async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false; // clipboard needs https or localhost
  }
}

export function CopyRow({ label, value }: { label: string; value: string }) {
  const { toast } = useUi();
  return (
    <Labeled label={label}>
      {(id) => (
        <div className="flex gap-2">
          <input id={id} readOnly className="field" value={value} onFocus={(e) => e.target.select()} />
          <Button icon="copy" aria-label={`Copy ${label}`} onClick={async () => { if (await copyText(value)) toast("Copied"); else toast("Your browser blocked copying. Select the text and copy it.", { tone: "bad" }); }} />
        </div>
      )}
    </Labeled>
  );
}

function WebhooksCard() {
  const { data } = useApi<{ radarr: string; sonarr: string }>("/connections/webhooks");
  if (!data) return null;
  return (
    <Card title="React to new downloads" help={HELP.webhooks} sub="Optional. In Radarr and Sonarr open Settings, Connect, add a Webhook, turn on 'On File Import' and 'On File Upgrade', and paste the address.">
      <CopyRow label="Radarr webhook" value={data.radarr} />
      <CopyRow label="Sonarr webhook" value={data.sonarr} />
    </Card>
  );
}

export function Connections() {
  return (
    <>
      <ArrCard app="radarr" />
      <ArrCard app="sonarr" />
      <PathMappingCard />
      <ArrCard app="bazarr" />
      <ArrCard app="plex" />
      <ArrCard app="jellyfin" />
      <ArrCard app="overseerr" />
      <WebhooksCard />
      <Card title="New titles" help={HELP.new_titles}>
        <SwitchRow k="radarr_default_include" label="Include new movies in automatic translation" />
        <SwitchRow k="sonarr_default_include" label="Include new shows in automatic translation" />
      </Card>
    </>
  );
}
