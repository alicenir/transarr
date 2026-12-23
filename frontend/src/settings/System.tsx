import { useRef, useState } from "react";
import { Button, Icon, Labeled, LinkButton, Loading, Toggle, useAction, useUi } from "../components/ui";
import { api, errText, useApi, type AuthState, type BackupInfo, type BackupList, type RestoreResult, type Status } from "../lib/api";
import { moment } from "../lib/format";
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
      <Card title="API key" help={HELP.api_key} sub="For other apps that talk to TransArr. Send it as the X-Api-Key header.">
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

export function System() {
  const { data: status, reload } = useApi<Status>("/status");
  const { busy, run } = useAction();
  const [looked, setLooked] = useState<{ update: string | null } | null>(null);
  if (!status) return <Loading />;
  const update = looked ? looked.update : status.update;
  const look = () => run("look", async () => { setLooked(null); setLooked(await api.post<{ update: string | null }>("/updates/check")); window.dispatchEvent(new Event("transarr:settings")); /* the note in the side menu */ await reload(); });
  const rows: [boolean, string][] = [
    [status.media_dir_exists, status.media_dir_exists ? `Media folder ${status.media_dir}` : `The media folder ${status.media_dir} can't be found. Check the volume in Docker.`],
    [status.ffprobe, status.ffprobe ? "Subtitles inside video files can be read" : "ffprobe is missing, so subtitles inside video files can't be read"],
  ];
  return (
    <Card title={`TransArr ${status.version}`} help={HELP.about} action={<div className="flex gap-2"><LinkButton href="/tasks">Tasks</LinkButton><LinkButton href="/log">Log</LinkButton></div>}>
      {update && (
        <div className="rounded-ctl bg-info-bg p-[18px]">
          <strong className="text-lg font-semibold">Version {update} is out</strong>
          <p className="mt-1 text-info">In Portainer, open the stack, press Pull and redeploy and switch on Re-pull image. With Docker Compose, run docker compose pull and docker compose up -d. Your settings and history stay.</p>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <Button icon="refresh" busy={busy === "look"} onClick={look}>Check for updates</Button>
        <span role="status" className="flex items-center gap-1.5 text-ok">{looked && !looked.update && <><Icon name="check" size={18} />You have the newest version</>}</span>
      </div>
      <ul className="grid gap-3">
        {rows.map(([ok, text]) => <li key={text} className="flex items-center gap-2.5"><Icon name={ok ? "check" : "warn"} size={18} className={`shrink-0 ${ok ? "text-ok" : "text-bad"}`} /><span className="min-w-0 wrap-anywhere">{text}</span></li>)}
      </ul>
      <SwitchRow k="update_check" label="Tell me when a new version is out" hint="Looks at the project's page on GitHub once a day. Nothing about you or your library is sent." />
    </Card>
  );
}

const KIND: Record<BackupInfo["kind"], string> = { scheduled: "Scheduled", manual: "Made by you", "before-restore": "Before a restore", uploaded: "Uploaded" };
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
    toast(r.restarting ? `Restoring. TransArr restarts in a moment.${keys}` : `Ready to restore. Restart TransArr to finish.${keys}`, { tone: r.keys_ok ? undefined : "bad" });
    if (r.restarting) window.setTimeout(() => window.location.reload(), 8000);
  };
  const confirm = (what: string) => ask({
    title: `Restore ${what}?`,
    body: "Everything TransArr knows is replaced with the backup: settings, services, history and names. What you have now is kept as a backup first, and subtitle files are not touched.",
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
      {data && !data.can_restart && <p className="text-sm text-mute">After a restore, restart TransArr to finish.</p>}
    </Card>
  );
}
