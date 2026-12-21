import { useState } from "react";
import { Button, Icon, Labeled, LinkButton, Loading, Toggle, useAction, useUi } from "../components/ui";
import { api, errText, useApi, type AuthState, type Status } from "../lib/api";
import { CopyRow } from "./Connections";
import { Card, useSettings } from "./store";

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
      <Card title="Login" sub="Recommended if anyone else can reach this address.">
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
            <div className="flex-1">Ask for a username and password{auth.user && <span className="block text-[15px] text-mute">Signed in as {auth.user}</span>}</div>
            <Toggle label="Ask for a username and password" checked={s.auth_enabled} onChange={setLogin} />
          </div>
        )}
      </Card>
      <Card title="API key" sub="For other apps that talk to TransArr. Send it as the X-Api-Key header.">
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
  const { data: status } = useApi<Status>("/status");
  if (!status) return <Loading />;
  const rows: [boolean, string][] = [
    [status.media_dir_exists, status.media_dir_exists ? `Media folder ${status.media_dir}` : `The media folder ${status.media_dir} can't be found. Check the volume in Docker.`],
    [status.ffprobe, status.ffprobe ? "Subtitles inside video files can be read" : "ffprobe is missing, so subtitles inside video files can't be read"],
  ];
  return (
    <Card title={`TransArr ${status.version}`} action={<div className="flex gap-2"><LinkButton href="/tasks">Tasks</LinkButton><LinkButton href="/log">Log</LinkButton></div>}>
      <ul className="grid gap-3">
        {rows.map(([ok, text]) => <li key={text} className="flex items-center gap-2.5"><Icon name={ok ? "check" : "warn"} size={18} className={`shrink-0 ${ok ? "text-ok" : "text-bad"}`} /><span className="min-w-0 wrap-anywhere">{text}</span></li>)}
      </ul>
    </Card>
  );
}
