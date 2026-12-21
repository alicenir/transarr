import { useState } from "react";
import { Button, Chips, Icon, Labeled, Loading, Problem, Spinner, Toggle, useAction, useUi } from "../components/ui";
import { api, errText, useApi, type AuthState, type LogEntry, type Status, type Task } from "../lib/api";
import { ago } from "../lib/format";
import { useDebounced, useLive } from "../lib/live";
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
            <div className="flex-1">Ask for a username and password{auth.user && <span className="block text-sm text-mute">Signed in as {auth.user}</span>}</div>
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

const LEVEL: Record<string, string> = { WARNING: "text-warn", ERROR: "text-bad", CRITICAL: "text-bad" };

export function System() {
  const { data: status } = useApi<Status>("/status");
  const { data: tasks, error, reload } = useApi<Task[]>("/tasks");
  const [level, setLevel] = useState("");
  const [q, setQ] = useState("");
  const { data: logs, setData: setLogs } = useApi<LogEntry[]>(`/logs?${new URLSearchParams({ ...(level && { level }), limit: "300" })}`);
  const soon = useDebounced(reload, 300);
  const { busy, run } = useAction();
  const rank = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"];
  useLive({
    "task.state": soon,
    log: (e) => { if (!level || rank.indexOf(e.level) >= rank.indexOf(level)) setLogs((l) => l && [...l, e].slice(-500)); },
  });
  const shown = (logs ?? []).filter((l) => !q || `${l.message} ${l.source}`.toLowerCase().includes(q.toLowerCase())).slice().sort((a, b) => b.time.localeCompare(a.time));
  return (
    <>
      <Card title="Tasks">
        {error && <Problem message={error} retry={reload} />}
        <ul className="-mt-1 grid gap-1">
          {tasks?.map((t) => (
            <li key={t.name} className="flex flex-wrap items-center gap-x-4 gap-y-1">
              <div className="min-w-0 flex-1 basis-56 py-1">
                <div className="font-medium">{t.title}</div>
                <div className={`text-sm break-words ${t.last_status === "error" ? "text-bad" : "text-mute"}`}>{t.last_run_at ? `Ran ${ago(t.last_run_at)}${t.last_message ? `: ${t.last_message}` : ""}` : "Hasn't run yet"}</div>
              </div>
              <span className="text-sm text-mute">{t.running ? <span className="flex items-center gap-2 text-accent"><Spinner size={14} />Running</span> : !t.enabled ? "Turned off" : t.next_run_at ? `Next ${ago(t.next_run_at)}` : ""}</span>
              <Button disabled={t.running} busy={busy === t.name} onClick={() => run(t.name, async () => { await api.post(`/tasks/${t.name}/run`); await reload(); })}>Run now</Button>
            </li>
          ))}
        </ul>
      </Card>
      {status && (
        <Card title="About" sub={`TransArr ${status.version}`}>
          <ul className="grid gap-2">
            <li className="flex items-center gap-2"><Icon name={status.media_dir_exists ? "check" : "warn"} size={16} className={status.media_dir_exists ? "text-ok" : "text-bad"} />Media folder {status.media_dir}{!status.media_dir_exists && " can't be found. Check the volume in Docker."}</li>
            <li className="flex items-center gap-2"><Icon name={status.ffprobe ? "check" : "warn"} size={16} className={status.ffprobe ? "text-ok" : "text-warn"} />{status.ffprobe ? "Subtitles inside video files can be read" : "ffprobe is missing, so subtitles inside video files can't be read"}</li>
          </ul>
        </Card>
      )}
      <Card title="Log">
        <div className="flex flex-wrap items-center gap-3">
          <Chips label="Log level" value={level} onChange={setLevel} options={[{ value: "", label: "Everything" }, { value: "WARNING", label: "Warnings" }, { value: "ERROR", label: "Errors" }]} />
          <input type="search" aria-label="Search the log" placeholder="Search the log" className="field sm:w-60!" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <ul className="max-h-[60vh] overflow-auto rounded-xl bg-ink p-3 text-sm" tabIndex={0} aria-label="Log entries, newest first">
          {shown.map((l, i) => (
            <li key={`${l.time}${i}`} className="flex gap-3 py-0.5">
              <time className="num shrink-0 text-mute" dateTime={l.time}>{new Date(l.time).toLocaleTimeString("en-GB")}</time>
              <span className={`min-w-0 break-words whitespace-pre-wrap ${LEVEL[l.level] ?? ""}`}>{l.message}</span>
            </li>
          ))}
          {logs && !shown.length && <li className="text-mute">Nothing logged{q || level ? " that matches" : " yet"}.</li>}
        </ul>
      </Card>
    </>
  );
}
