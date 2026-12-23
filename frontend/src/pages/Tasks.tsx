import { useState } from "react";
import { CheckupCard } from "../components/Checkup";
import { KeptCard } from "../components/Kept";
import { Bar, btnClass, Button, Choices, Icon, LinkButton, Loading, PageHead, Problem, Spinner, useAction, useUi } from "../components/ui";
import { api, useApi, type Leftover, type Settings, type Stats, type Task } from "../lib/api";
import { ago, count, plural } from "../lib/format";
import { useTarget } from "../lib/langs";
import { useDebounced, useLive, useLiveStatus } from "../lib/live";
import { Link } from "../lib/router";

type Kind = "movies" | "shows";
const RUNS: [string, string][] = [["15 * * * *", "every hour"], ["0 */6 * * *", "every 6 hours"], ["0 4 * * *", "once a day"], ["", "only when I ask"]];

/** Tasks and Log; on phones also Stats, which has no room in the bottom bar. */
export function TasksTabs({ here }: { here: "tasks" | "log" }) {
  const { failures } = useLiveStatus();
  const tab = (id: "tasks" | "log", label: string) => <Link href={`/${id}`} aria-current={here === id ? "page" : undefined} className={btnClass(here === id ? "primary" : "soft")}>{label}{id === "log" && failures > 0 && <span className={here === "log" ? "" : "text-bad"}>{count(failures)} failed</span>}</Link>;
  return (
    <nav aria-label="Tasks and log" className="flex gap-2">
      {tab("tasks", "Tasks")}{tab("log", "Log")}
    </nav>
  );
}

function LibraryCard({ kind, task, total, step, schedule, held, onSchedule, onDone }: { kind: Kind; task: Task; total: string; step?: [number, number]; schedule: string; held: string[]; onSchedule: (v: string) => void; onDone: () => Promise<unknown> }) {
  const { busy, run } = useAction();
  const { ask, toast } = useUi();
  const name = kind === "movies" ? "Movies" : "TV shows";
  const app = kind === "movies" ? "Radarr" : "Sonarr";
  const known = RUNS.some(([v]) => v === schedule);
  if (!task.enabled && !task.running) {
    return <section className="card flex flex-col items-start gap-4"><div><h2>{name}</h2><p className="mt-1.5 text-mute">{app} isn't connected yet.</p></div><LinkButton href="/settings/connections">Connect {app}</LinkButton></section>;
  }
  const pct = task.running ? (step && step[1] ? (100 * step[0]) / step[1] : 3) : 100;
  const failed = task.last_status === "error";
  return (
    <section className="card flex flex-col gap-[18px]">
      <div className="flex items-start justify-between gap-4">
        <div><h2>{name}</h2><p className="num mt-1.5 text-mute">{total}</p></div>
        <Button busy={task.running || busy === "go"} onClick={() => run("go", async () => { await api.post(`/tasks/${task.name}/run`); await onDone(); })}>{task.running ? "Syncing" : "Sync now"}</Button>
      </div>
      <Bar label={`${name} sync`} value={pct} tone={task.running ? "bg-accent" : failed ? "bg-bad" : "bg-ok"} />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <span className={`min-w-0 flex-1 basis-56 break-words ${failed && !task.running ? "text-bad" : ""}`}>
          {task.running ? (step && step[1] ? `Checking files, ${count(step[0])} of ${count(step[1])}` : `Asking ${app} what's new`)
            : task.last_run_at ? `${task.last_message || "Done"}, ${ago(task.last_run_at)}` : "Not synced yet"}
        </span>
        <label className="flex items-center gap-2.5 text-mute">Runs
          <select className="field min-h-12! w-auto! text-text" value={schedule} onChange={(e) => onSchedule(e.target.value)}>
            {RUNS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            {!known && <option value={schedule}>on its own schedule</option>}
          </select>
        </label>
      </div>
      {held.length > 0 && (
        <div role="alert" className="rounded-ctl bg-warn-bg p-[18px]">
          <strong className="text-lg font-semibold">{plural(held.length, "title")} vanished at once</strong>
          <p className="mt-1 text-[#ecd9bd]">Nothing was removed here, in case your NAS or {app} was offline. {held.slice(0, 4).join(", ")}{held.length > 4 && ` and ${held.length - 4} more`}.</p>
          <Button className="mt-3" busy={busy === "held"} onClick={async () => {
            if (await ask({ title: `Remove ${plural(held.length, "title")} from TransArr?`, body: `Do this only if you really deleted them from ${app}. No files are deleted by this.`, confirm: "Yes, I deleted them", danger: true }))
              await run("held", async () => { toast((await api.post<{ message: string }>("/library/confirm-removed", { kind })).message); await onDone(); });
          }}>I deleted them</Button>
        </div>
      )}
    </section>
  );
}

function Leftovers({ items, onDone }: { items: Leftover[]; onDone: () => Promise<unknown> }) {
  const { name } = useTarget();
  const { busy, run } = useAction();
  const { toast } = useUi();
  const [off, setOff] = useState<Set<string>>(new Set());
  const [asking, setAsking] = useState(false);
  const picked = items.filter((l) => !off.has(l.key));
  const files = picked.reduce((a, l) => a + l.files.length, 0);
  const things = `${count(files)} ${name} ${files === 1 ? "file" : "files"}`;
  if (!items.length) return <section className="card"><h2>Nothing to clean up</h2><p className="mt-1.5 text-mute">When a movie or show is deleted, the {name} files it leaves behind show up here.</p></section>;
  const remove = () => run("del", async () => {
    const r = await api.post<{ deleted: number; kept: number; failed: number }>("/leftovers/delete", { keys: picked.map((l) => l.key) });
    setAsking(false);
    toast(`${plural(r.deleted, "file")} deleted${r.kept ? `, ${r.kept} kept because they were changed since` : ""}${r.failed ? `, ${r.failed} could not be deleted` : ""}`, { tone: r.failed ? "bad" : "ok" });
    await onDone();
  });
  return (
    <section className="card">
      <h2>{plural(items.length, "deleted title")} left files behind</h2>
      <p className="mt-1.5 mb-3 text-mute">They are already gone from your library here. Choose which leftover {name} files to delete.</p>
      <ul className="max-h-[480px] overflow-y-auto">
        {items.map((l) => (
          <li key={l.key}>
            <label className="flex min-h-[72px] cursor-pointer items-center gap-4 py-1.5">
              <input type="checkbox" className="box" checked={!off.has(l.key)} onChange={() => setOff((s) => { const n = new Set(s); if (!n.delete(l.key)) n.add(l.key); return n; })} />
              <span className="min-w-0 flex-1"><span className="block text-lg font-medium break-words">{l.title}</span><span className="text-mute">{l.reason === "replaced" ? "Video replaced" : l.kind === "movie" ? "Deleted from Radarr" : "Deleted from Sonarr"}{l.removed_at && `, ${ago(l.removed_at)}`}</span></span>
              <span className="num text-right" title={l.files.join("\n")}>{plural(l.files.length, "file")}</span>
            </label>
          </li>
        ))}
      </ul>
      {!asking ? (
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3.5">
          <span className="flex-1 basis-72 text-mute">Only {name} files that TransArr made are deleted. Videos and your other subtitles stay.</span>
          <Button variant="accent" disabled={!files} onClick={() => setAsking(true)}>{files ? `Delete ${things}` : "Choose something first"}</Button>
        </div>
      ) : (
        <div role="alertdialog" aria-label="Confirm cleanup" className="mt-4 flex flex-wrap items-center justify-between gap-3.5 rounded-ctl bg-bad-bg p-[18px]">
          <strong className="flex-1 basis-72 text-lg font-semibold">Delete {things} from your NAS? This can't be undone.</strong>
          <span className="flex gap-2.5"><Button autoFocus onClick={() => setAsking(false)}>Keep them</Button><Button variant="danger" busy={busy === "del"} onClick={remove}>Delete</Button></span>
        </div>
      )}
    </section>
  );
}

export function TasksPage() {
  const { data: tasks, error, reload } = useApi<Task[]>("/tasks");
  const { data: settings, setData: setSettings, reload: reloadSettings } = useApi<Settings>("/settings");
  const { data: left, reload: reloadLeft } = useApi<Leftover[]>("/leftovers");
  const { data: stats, reload: reloadStats } = useApi<Stats>("/stats");
  const { name } = useTarget();
  const { busy, run } = useAction();
  const [step, setStep] = useState<Partial<Record<Kind, [number, number]>>>({});
  const all = async () => { await Promise.all([reload(), reloadSettings(), reloadLeft(), reloadStats()]); };
  const soon = useDebounced(() => void all(), 400);
  useLive({
    "task.state": (e) => { if (e.status !== "running") setStep(({ [e.name.replace("_sync", "") as Kind]: _, ...rest }) => rest); soon(); },
    "sync.progress": (e) => setStep((s) => ({ ...s, [e.kind]: [e.done, e.total] })),
    "leftovers.changed": soon, "library.changed": soon, reconnected: soon,
  });
  if (error && !tasks) return <><PageHead title="Tasks" /><Problem message={error} retry={reload} /></>;
  if (!tasks || !settings) return <Loading />;
  const get = (n: string) => tasks.find((t) => t.name === n)!;
  const libs: [Kind, Task][] = [["movies", get("movies_sync")], ["shows", get("shows_sync")]];
  const syncing = libs.some(([, t]) => t.running);
  const on = libs.filter(([, t]) => t.enabled);
  const broken = on.some(([, t]) => t.last_status === "error");
  const never = on.length > 0 && on.every(([, t]) => !t.last_run_at);
  const save = (p: Partial<Settings>) => run("save", async () => setSettings((await api.patch<{ settings: Settings }>("/settings", p)).settings));
  const lib = stats?.library;
  return (
    <>
      <PageHead title={syncing ? "Syncing your library" : !on.length ? "Nothing to sync yet" : broken ? "The last sync failed" : never ? "Not synced yet" : "Your library is in sync"}
        sub={syncing ? "You can leave this page. It keeps going." : !on.length ? "Connect Radarr or Sonarr and your titles show up here." : "New titles show up on their own. Sync now if you just added something."}>
        {on.length > 0 && <Button variant="primary" busy={syncing || busy === "sync"} onClick={() => run("sync", async () => { await api.post("/library/sync"); await reload(); })}>Sync everything</Button>}
      </PageHead>
      <TasksTabs here="tasks" />
      <div className="grid gap-6 lg:grid-cols-2">
        {libs.map(([kind, t]) => (
          <LibraryCard key={kind} kind={kind} task={t} step={step[kind]} schedule={settings[`${kind}_schedule`]} held={settings[`${kind}_held`]} onDone={all}
            total={!lib ? "" : kind === "movies" ? `${plural(lib.movies, "movie")} in your library` : `${plural(lib.shows, "show")}, ${plural(lib.episodes, "episode")}`}
            onSchedule={(v) => void save({ [`${kind}_schedule`]: v })} />
        ))}
      </div>
      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1.6fr)_minmax(340px,1fr)]">
        {left ? <Leftovers items={left} onDone={all} /> : <Loading />}
        <section className="card">
          <h2 className="mb-3.5">When a title is deleted</h2>
          <Choices label="When a title is deleted" value={settings.leftovers_mode} onChange={(leftovers_mode) => void save({ leftovers_mode })} options={[
            { value: "ask", title: "Ask me about leftover files", text: `The title leaves TransArr. Its ${name} files wait here for your OK.` },
            { value: "delete", title: `Delete its ${name} files too`, text: "TransArr removes the files it made, without asking." },
          ]} />
          <p className="mt-4 text-mute">If your NAS is offline, or a lot of titles vanish at once, cleanup stops and asks you first.</p>
        </section>
      </div>
      <CheckupCard language={name} undo={settings.undo_enabled} />
      <KeptCard />
      <section className="card">
        <h2 className="mb-2">Other tasks</h2>
        <ul>
          {tasks.filter((t) => !t.name.endsWith("_sync")).map((t) => (
            <li key={t.name} className="flex min-h-[72px] flex-wrap items-center gap-x-5 gap-y-1 py-2">
              <span className="flex-[2_1_240px] text-lg font-medium">{t.title}</span>
              <span className="flex-[1_1_150px] text-mute">{t.running ? <span className="flex items-center gap-2 text-accent"><Spinner size={14} />Running</span> : t.name === "automation" && !t.enabled ? <Link href="/settings/automation" className="underline hover:text-text">Turned off</Link> : t.next_run_at ? `Next ${ago(t.next_run_at)}` : "Only when you ask"}</span>
              <span className={`flex-[1_1_220px] break-words ${t.last_status === "error" ? "text-bad" : ""}`}>{t.last_run_at ? `${t.last_message || "Done"}, ${ago(t.last_run_at)}` : "Hasn't run yet"}</span>
              <Button aria-label={`Run now: ${t.title}`} disabled={t.running} busy={busy === t.name} onClick={() => run(t.name, async () => { await api.post(`/tasks/${t.name}/run`); await reload(); })}>Run now</Button>
            </li>
          ))}
        </ul>
        {broken && <p className="mt-2 flex items-center gap-2 text-mute"><Icon name="warn" size={18} className="text-bad" />The log says what went wrong and how to fix it.</p>}
      </section>
    </>
  );
}
