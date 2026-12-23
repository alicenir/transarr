import { useEffect, useRef, useState } from "react";
import { Button, Icon, Labeled, LinkButton, Loading, Spinner, Toggle, useAction, useUi } from "../components/ui";
import { api, errText, useApi, type AuthState, type BackupInfo, type BackupList, type ReleaseNotes, type RestoreResult, type Status } from "../lib/api";
import { moment } from "../lib/format";
import { useLive } from "../lib/live";
import { CopyRow } from "./Connections";
import { Card, NumberRow, ScheduleRow, SwitchRow, useSettings } from "./store";
import { HELP } from "./help";

export function CredentialsForm({ submit, action, isNew }: { submit: (username: string, password: string) => Promise<void>; action: string; isNew?: boolean }) {
  const [u, setU] = useState("");
  const [p, setP] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <form className="grid max-w-md gap-4" onSubmit={async (e) => {
      e.preventDefault();
      setBusy(true);
      setError(null);
      try { await submit(u.trim(), p); } catch (x) { const t = errText(x); setError(t.charAt(0).toUpperCase() + t.slice(1)); } finally { setBusy(false); }
    }}>
      <Labeled label="Username">{(id) => <input id={id} className="field" autoComplete="username" autoCapitalize="none" value={u} onChange={(e) => setU(e.target.value)} />}</Labeled>
      <Labeled label="Password" hint={isNew ? "At least 8 characters." : undefined} error={error}>
        {(id) => <input id={id} type="password" className="field" autoComplete={isNew ? "new-password" : "current-password"} value={p} onChange={(e) => setP(e.target.value)} />}
      </Labeled>
      <div><Button type="submit" variant="primary" busy={busy} disabled={!u.trim() || (isNew ? p.length < 8 : !p)}>{action}</Button></div>
    </form>
  );
}

export function Security({ onAuthChange }: { onAuthChange: () => void }) {
  const { data: auth, reload } = useApi<AuthState>("/auth/state");
  const { s, save, reload: reloadSettings } = useSettings();
  const { busy, run } = useAction();
  const { ask, toast } = useUi();
  const [key, setKey] = useState<string | null>(null);
  if (!auth) return <Loading />;
  const setLogin = async (on: boolean) => {
    if (!on && !(await ask({ title: "Turn off login?", body: "Anyone who can reach this address can then change settings and start translations.", confirm: "Turn off login", danger: true }))) return;
    if (await save({ auth_enabled: on })) { await reload(); onAuthChange(); }
  };
  return (
    <>
      <Card title="Login" help={HELP.login} sub="Recommended if anyone else can reach this address.">
        {!auth.has_users ? (
          <CredentialsForm isNew action="Create login" submit={async (username, password) => {
            await api.post("/auth/users", { username, password });
            await api.post("/auth/login", { username, password });
            await save({ auth_enabled: true });
            await reload();
            onAuthChange();
          }} />
        ) : (
          <div className="flex items-center gap-3">
            <div className="flex-1">Ask for a username and password{auth.user && <span className="block text-sm text-mute">Signed in as {auth.user}</span>}</div>
            <Toggle label="Ask for a username and password" checked={s.auth_enabled} onChange={setLogin} />
          </div>
        )}
      </Card>
      <Card title="API key" help={HELP.api_key} sub="For other apps that talk to TransAI. Send it as the X-Api-Key header.">
        {key ? <CopyRow label="API key" value={key} /> : <div><Button busy={busy === "show"} onClick={() => run("show", async () => setKey((await api.get<{ api_key: string }>("/settings/api-key")).api_key))}>Show key</Button></div>}
        <div>
          <Button variant="ghost" busy={busy === "new"} onClick={async () => {
            if (!(await ask({ title: "Create a new API key?", body: "The current key stops working at once, including in webhook addresses that contain it.", confirm: "Create new key", danger: true }))) return;
            await run("new", async () => { setKey((await api.post<{ api_key: string }>("/settings/api-key/regenerate")).api_key); await reloadSettings(); toast("New API key created"); });
          }}>Create a new key</Button>
        </div>
      </Card>
    </>
  );
}

const day = (iso: string) => new Date(`${iso}T12:00`).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });

function Points({ items }: { items: ReleaseNotes["items"] }) {
  return (
    <ul className="grid max-w-[70ch] list-disc gap-1.5 pl-5 text-soft marker:text-mute">
      {items.map((x) => <li key={x.lead + x.text}>{x.lead && <strong className="font-medium text-text">{x.lead} </strong>}{x.text}</li>)}
    </ul>
  );
}
function Versions({ list }: { list: ReleaseNotes[] }) {
  return <div className="grid gap-5">{list.map((v) => <section key={v.version} className="grid gap-2"><h3 className="font-semibold">{v.version}{v.date && <span className="ml-2 text-sm font-normal text-mute">{day(v.date)}</span>}</h3><Points items={v.items} /></section>)}</div>;
}

/** Release notes, from the file that came with this version. */
export function WhatsNew() {
  const { data, error } = useApi<{ notes: ReleaseNotes[] }>("/updates/notes");
  useEffect(() => {
    if (data) void api.post("/updates/notes/seen").then(() => window.dispatchEvent(new Event("transarr:settings"))).catch(() => undefined);
  }, [data]);
  const [now, ...before] = data?.notes ?? [];
  return (
    <Card title="What's new" help={HELP.whats_new} sub={now && `In version ${now.version}${now.date ? `, ${day(now.date)}` : ""}.`}>
      {now ? <Points items={now.items} /> : error || data ? <p className="text-mute">The release notes could not be read.</p> : <Loading />}
      {before.length > 0 && (
        <details>
          <summary className="inline-flex min-h-11 items-center text-mute hover:text-text">Earlier versions</summary>
          <div className="mt-3"><Versions list={before} /></div>
        </details>
      )}
    </Card>
  );
}

type Looked = { version: string; update: string | null; ready: boolean | null };

export function System() {
  const { data: status, reload } = useApi<Status>("/status");
  const { s } = useSettings();
  const { busy, run } = useAction();
  const { ask } = useUi();
  const [looked, setLooked] = useState<Looked | null>(null);
  const loaded = useRef<string | null>(null); // the version this page came from
  if (status && !loaded.current) loaded.current = status.version;
  const hook = s.update_hook.set;
  // the new version is running: load its pages too
  useLive({
    reconnected: async () => {
      const h = await api.get<{ version: string }>("/health").catch(() => null);
      if (h && loaded.current && h.version !== loaded.current) window.location.reload();
      else await reload();
    },
    "log.entry": () => void reload(),
  });
  const look = () => run("look", async () => { setLooked(null); setLooked(await api.post<Looked>("/updates/check")); window.dispatchEvent(new Event("transarr:settings")); /* the note in the side menu */ await reload(); });
  // a version is out and there is a button for it: can it be downloaded yet?
  const known = status?.update ?? null;
  const updating = status?.updating ?? null;
  useEffect(() => {
    if (known && hook && !updating) void api.post<Looked>("/updates/check").then(setLooked).catch(() => undefined);
  }, [known, hook, updating]);
  const { data: news, reload: reloadNews } = useApi<{ coming: ReleaseNotes[] }>("/updates/notes");
  useEffect(() => { if (looked?.update) void reloadNews(); }, [looked?.update, reloadNews]);
  if (!status) return <Loading />;
  const update = looked ? looked.update : known;
  const start = async () => {
    if (!(await ask({ title: `Update to ${update}?`, body: "Your settings and history are backed up first. TransAI is away for a few minutes while Portainer installs the new version. A translation that is running continues afterwards.", confirm: "Update now" }))) return;
    await run("update", async () => { await api.post("/updates/start"); await reload(); });
  };
  const rows: [boolean, string][] = [
    [status.media_dir_exists, status.media_dir_exists ? `Media folder ${status.media_dir}` : `The media folder ${status.media_dir} can't be found. Check the volume in Docker.`],
    [status.ffprobe, status.ffprobe ? "Subtitles inside video files can be read" : "ffprobe is missing, so subtitles inside video files can't be read"],
  ];
  return (
    <Card title={`TransAI ${status.version}`} help={HELP.about} action={<div className="flex gap-2"><LinkButton href="/tasks">Tasks</LinkButton><LinkButton href="/log">Log</LinkButton></div>}>
      {updating ? (
        <div role="status" className="rounded-ctl bg-info-bg p-[18px]">
          <strong className="flex items-center gap-2.5 text-lg font-semibold"><Spinner size={18} />Updating to {updating}</strong>
          <p className="mt-1 text-info">Portainer is downloading it. TransAI goes away for a moment and this page then opens again by itself. On a slow connection this can take several minutes.</p>
        </div>
      ) : update && (
        <div className="rounded-ctl bg-info-bg p-[18px]">
          <strong className="text-lg font-semibold">Version {update} is out</strong>
          {!hook ? <p className="mt-1 text-info">In Portainer, open the stack, press Pull and redeploy and switch on Re-pull image. With Docker Compose, run docker compose pull and docker compose up -d. Your settings and history stay.</p>
            : looked?.ready ? <div className="mt-3"><Button variant="primary" busy={busy === "update"} onClick={() => void start()}>Update now</Button></div>
              : <p className="mt-1 text-info">{looked?.ready === false ? "GitHub is still building it. Check for updates again in a few minutes." : "Checking whether it can be downloaded yet. If the button doesn't appear, press Check for updates."}</p>}
          {!!news?.coming.length && (
            <div className="mt-5 grid gap-3">
              <h3 className="font-medium text-info">What it brings</h3>
              {news.coming.length === 1 ? <Points items={news.coming[0].items} /> : <Versions list={news.coming} />}
            </div>
          )}
        </div>
      )}
      {!updating && status.update_problem && <p role="alert" className="flex items-start gap-2.5 text-warn"><Icon name="warn" size={18} className="mt-0.5 shrink-0" /><span className="min-w-0">The last update did not work. {status.update_problem}</span></p>}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <Button icon="refresh" busy={busy === "look"} disabled={!!updating} onClick={look}>Check for updates</Button>
        <span role="status" className="flex items-center gap-1.5 text-ok">{looked && !looked.update && <><Icon name="check" size={18} />You have the newest version</>}</span>
      </div>
      <ul className="grid gap-3">
        {rows.map(([ok, text]) => <li key={text} className="flex items-center gap-2.5"><Icon name={ok ? "check" : "warn"} size={18} className={`shrink-0 ${ok ? "text-ok" : "text-bad"}`} /><span className="min-w-0 wrap-anywhere">{text}</span></li>)}
      </ul>
      <SwitchRow k="update_check" label="Tell me when a new version is out" hint="Looks at the project's page on GitHub once a day. Nothing about you or your library is sent." />
    </Card>
  );
}

/** The webhook Portainer makes for this stack, so TransAI can ask it for the new version. */
export function UpdateLink() {
  const { s, save, reload } = useSettings();
  const { busy, run } = useAction();
  const { toast } = useUi();
  const [link, setLink] = useState("");
  const [error, setError] = useState<string | null>(null);
  const saved = s.update_hook.set;
  const add = () => run("link", async () => {
    setError(null);
    try {
      await api.post("/updates/link", { link: link.trim() });
      setLink("");
      await reload();
      toast("Portainer answered. The link is saved.");
    } catch (e) { setError(errText(e)); }
  });
  return (
    <Card title="Update with one button" help={HELP.update_link} sub="For installs in Portainer that come from GitHub." action={saved && <span className="flex min-h-8 items-center gap-1.5 text-sm text-ok"><Icon name="check" size={16} />On</span>}>
      {!saved && (
        <ol className="grid max-w-[65ch] list-decimal gap-1 pl-5 text-sm text-mute marker:text-mute">
          <li>In Portainer, open the stack of TransAI.</li>
          <li>If it shows <span className="text-text">Webhook</span>, press <span className="text-text">Copy link</span> beside it. In older versions, switch on <span className="text-text">GitOps updates</span> first and choose <span className="text-text">Webhook</span>.</li>
          <li>Paste the link here.</li>
        </ol>
      )}
      {!saved && <p className="max-w-[65ch] text-sm text-mute">No webhook there, or an <span className="text-text">Editor</span> tab? Then the stack has to be made again from GitHub once. Your settings stay. <a href="https://github.com/alicenir/transarr/blob/main/docs/USER-GUIDE.md#a-stack-with-the-update-now-button" target="_blank" rel="noreferrer" className="text-accent underline">Follow these steps</a></p>}
      <form className="grid gap-4" onSubmit={(e) => { e.preventDefault(); void add(); }}>
        <Labeled label="Link from Portainer" error={error} hint="Keep it private. Anyone who has it can restart TransAI.">
          {(id) => <input id={id} type="password" className="field" autoComplete="new-password" spellCheck={false} placeholder={saved ? `Saved (${s.update_hook.masked})` : "https://192.168.1.10:9443/api/stacks/webhooks/…"} value={link} onChange={(e) => setLink(e.target.value)} />}
        </Labeled>
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" variant={saved ? "soft" : "primary"} busy={busy === "link"} disabled={!link.trim() || !!busy}>{saved ? "Save the new link" : "Save link"}</Button>
          {saved && <Button variant="ghost" onClick={async () => { if (await save({ update_hook: "", update_auto: false })) setLink(""); }}>Turn off</Button>}
        </div>
      </form>
      {saved && s.update_check && <SwitchRow k="update_auto" label="Install new versions by itself" hint="Every morning at 06:20, when there is one. A backup is made first. A version that didn't work is not tried again by itself." />}
    </Card>
  );
}

const KIND: Record<BackupInfo["kind"], string> = { scheduled: "Scheduled", manual: "Made by you", "before-restore": "Before a restore", "before-update": "Before an update", uploaded: "Uploaded" };
const mb = (n: number) => (n < 1_048_576 ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / 1_048_576).toFixed(1)} MB`);

/** Settings, services, history, names and terms in one file; restored at the next start. */
export function Backups() {
  const { s } = useSettings();
  const { data, reload } = useApi<BackupList>("/backups");
  const { busy, run } = useAction();
  const { ask, toast } = useUi();
  const file = useRef<HTMLInputElement>(null);
  const restarted = (r: RestoreResult) => {
    const keys = r.keys_ok ? "" : " Its keys came from another install, so type them again under AI services and Connections.";
    toast(r.restarting ? `Restoring. TransAI restarts in a moment.${keys}` : `Ready to restore. Restart TransAI to finish.${keys}`, { tone: r.keys_ok ? undefined : "bad" });
    if (r.restarting) window.setTimeout(() => window.location.reload(), 8000);
  };
  const confirm = (what: string) => ask({
    title: `Restore ${what}?`,
    body: "Everything TransAI knows is replaced with the backup: settings, services, history and names. What you have now is kept as a backup first, and subtitle files are not touched.",
    confirm: "Restore", danger: true,
  });
  const restore = async (b: BackupInfo) => {
    if (!(await confirm(`the backup from ${moment(b.created)}`))) return;
    await run(`r:${b.name}`, async () => restarted(await api.post<RestoreResult>("/backups/restore", { name: b.name })));
  };
  const upload = async (f: File) => {
    if (!(await confirm(f.name))) return;
    await run("upload", async () => {
      const res = await fetch("/api/backups/upload", { method: "POST", body: f, headers: { "Content-Type": "application/octet-stream" } });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.detail ?? "The backup could not be read.");
      restarted(body as RestoreResult);
    });
  };
  return (
    <Card title="Backups" help={HELP.backups} sub="Settings, AI services, history, names and terms in one file. Keys stay encrypted with this install's secret key.">
      <SwitchRow k="backup_enabled" label="Back up on a schedule" hint="Saved in /config/backups. Backups you make yourself are never removed automatically." />
      {s.backup_enabled && <div className="grid gap-5 sm:grid-cols-[2fr_1fr]"><ScheduleRow k="backup_schedule" label="When" /><NumberRow k="backup_keep" label="Scheduled backups to keep" min={1} max={60} /></div>}
      <div className="flex flex-wrap gap-2.5">
        <Button icon="box" busy={busy === "make"} onClick={() => run("make", async () => { await api.post("/backups"); await reload(); toast("Backup saved"); })}>Back up now</Button>
        <Button icon="refresh" busy={busy === "upload"} onClick={() => file.current?.click()}>Restore from a file</Button>
        <input ref={file} type="file" accept=".db,application/vnd.sqlite3" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) void upload(f); }} />
      </div>
      {!data ? <Loading /> : data.backups.length === 0 ? <p className="text-mute">No backups yet.</p> : (
        <ul className="grid gap-1">
          {data.backups.map((b) => (
            <li key={b.name} className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-ctl bg-s2 px-4 py-2">
              <span className="min-w-0 flex-1"><span className="block font-medium">{moment(b.created)}</span><span className="text-sm text-mute">{KIND[b.kind]} · {mb(b.size)}</span></span>
              <a href={`/api/backups/${encodeURIComponent(b.name)}`} download className="press inline-flex min-h-12 items-center rounded-ctl px-3 text-soft hover:bg-s3 hover:text-text">Download</a>
              <Button busy={busy === `r:${b.name}`} onClick={() => void restore(b)}>Restore</Button>
              <Button icon="trash" aria-label={`Delete the backup from ${moment(b.created)}`} onClick={async () => {
                if (!(await ask({ title: "Delete this backup?", body: `The backup from ${moment(b.created)} is removed for good.`, confirm: "Delete", danger: true }))) return;
                await run(`d:${b.name}`, async () => { await api.del(`/backups/${encodeURIComponent(b.name)}`); await reload(); });
              }} />
            </li>
          ))}
        </ul>
      )}
      {data && !data.can_restart && <p className="text-sm text-mute">After a restore, restart TransAI to finish.</p>}
    </Card>
  );
}
