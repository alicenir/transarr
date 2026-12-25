import { useState } from "react";
import { Button, Chips, Icon, Loading, PageHead, Problem, SearchField, useAction, useUi } from "../components/ui";
import { api, useApi, type LogEntry } from "../lib/api";
import { moment, plural } from "../lib/format";
import { useDebounced, useLive } from "../lib/live";
import { navigate, setQuery, useLocation } from "../lib/router";
import { copyText } from "../settings/Connections";
import { TasksTabs } from "./Tasks";

const ACT = { retry: "Try again", services: "Open AI services", connections: "Open connections", system: "Open updates", task: "Run it again", rescan: "Look again", check: "Open it", title: "Open the title" } as const;

function Entry({ e, onDone }: { e: LogEntry; onDone: () => Promise<unknown> }) {
  const [open, setOpen] = useState(false);
  const { busy, run } = useAction();
  const { toast } = useUi();
  const bad = e.failure && !e.resolved;
  const act = () => {
    if (e.action === "services") return navigate("/settings/services");
    if (e.action === "connections") return navigate("/settings/connections");
    if (e.action === "system") return navigate("/settings/system");
    if (e.action === "check") return navigate(`/check/${e.action_ref}`);
    if (e.action === "title") return navigate(`/${e.action_ref}`);
    void run("act", async () => {
      if (e.action === "retry") { await api.post(`/requests/${e.action_ref}/resume`); toast("Trying again", { href: "/queue", hrefLabel: "Open queue" }); }
      if (e.action === "task") { await api.post(`/tasks/${e.action_ref}/run`); toast("Started", { href: "/tasks", hrefLabel: "Open tasks" }); }
      if (e.action === "rescan") await api.post(`/movies/${e.action_ref}/rescan`);
      await onDone();
    });
  };
  const usable = e.action && (e.action_ref || e.action === "services" || e.action === "connections" || e.action === "system");
  return (
    <li className="flex flex-wrap items-start gap-x-5 gap-y-2.5 py-[18px]">
      <time dateTime={e.time} className="num w-[130px] shrink-0 text-mute">{moment(e.time)}</time>
      <div className="min-w-0 flex-1 basis-72">
        <strong className="block text-xl font-medium break-words">{e.title}</strong>
        <span className={`break-words ${bad ? "text-bad" : e.failure ? "text-ok" : "text-mute"}`}>{e.failure && e.resolved ? "Solved" : e.hint}</span>
        {open && e.detail && <pre className="mt-3 rounded-ctl bg-s2 p-4 font-mono text-sm leading-relaxed wrap-anywhere whitespace-pre-wrap text-soft">{e.detail}</pre>}
      </div>
      <div className="flex flex-wrap gap-2">
        {e.detail && <Button aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Hide details" : "Details"}</Button>}
        {bad && usable && <Button variant="accent" busy={busy === "act"} onClick={act}>{ACT[e.action!]}</Button>}
        {bad && <Button variant="ghost" icon="check" aria-label={`Mark as solved: ${e.title}`} busy={busy === "ok"} onClick={() => run("ok", async () => { await api.post(`/log/${e.id}/resolve`); await onDone(); })}>Solved</Button>}
      </div>
    </li>
  );
}

export function LogPage() {
  const { query } = useLocation();
  const show = query.get("show") === "all" ? "all" : "failures";
  const [q, setQ] = useState("");
  const [limit, setLimit] = useState(100);
  const { data, error, reload } = useApi<{ open_failures: number; items: LogEntry[] }>(`/log?${new URLSearchParams({ limit: String(limit), ...(show === "failures" && { failures: "true" }), ...(q.trim() && { q: q.trim() }) })}`);
  const { toast } = useUi();
  const { busy, run } = useAction();
  const soon = useDebounced(reload, 300);
  useLive({ "log.entry": soon, "log.resolved": soon, reconnected: soon });
  if (error && !data) return <><PageHead title="Log" /><Problem message={error} retry={reload} /></>;
  if (!data) return <Loading />;
  const n = data.open_failures;
  const copy = () => run("copy", async () => {
    const r = await fetch("/api/log/export");
    if (!r.ok) throw new Error("The log could not be read. Try again.");
    const text = await r.text();
    if (await copyText(text)) return toast("Copied. Paste it wherever you ask for help.");
    // copying needs https or localhost: hand over a file instead
    const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(new Blob([text], { type: "text/plain" })), download: "transarr-log.txt" });
    a.click();
    URL.revokeObjectURL(a.href);
    toast("Saved as transarr-log.txt");
  });
  return (
    <>
      <PageHead title={n ? `${plural(n, "thing")} failed` : "Nothing needs you"} sub="Finished lines are always kept, so trying again never starts over.">
        <Button busy={busy === "copy"} onClick={copy}>Copy the log</Button>
      </PageHead>
      <TasksTabs here="log" />
      <section className="card">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <Chips label="Show" value={show} onChange={(v) => setQuery({ show: v === "all" ? "all" : null })} options={[{ value: "failures", label: "Failures" }, { value: "all", label: "Everything" }]} />
          <SearchField label="Search the log" placeholder="Search by title or problem" value={q} onChange={setQ} />
        </div>
        <ul>{data.items.map((e) => <Entry key={e.id} e={e} onDone={reload} />)}</ul>
        {!data.items.length && <p className="my-6 flex items-center gap-2 text-lg text-mute">{!q && show === "failures" && <Icon name="check" className="text-ok" />}{q ? "Nothing in the log matches." : show === "failures" ? "No failures in the last 30 days." : "Nothing has happened yet."}</p>}
        {data.items.length >= limit && limit < 1000 && <Button className="mt-2" onClick={() => setLimit(Math.min(1000, limit + 300))}>Show older</Button>}
        <p className="mt-3 text-mute">Kept for 30 days, also after a restart. Keys and passwords are never written here.</p>
      </section>
    </>
  );
}
