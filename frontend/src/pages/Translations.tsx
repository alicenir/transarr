import { useMemo, useState, type ReactNode } from "react";
import { isActive, StatusText } from "../components/media";
import { Button, Chips, Empty, Icon, LinkButton, Loading, PageHead, Pager, Problem, useAction, useUi } from "../components/ui";
import { api, errText, useApi, type Line, type Page, type Req, type ReqDetail, type ReqStatus } from "../lib/api";
import { ago, clock, money, plural, reason } from "../lib/format";
import { useLangs } from "../lib/langs";
import { useDebounced, useLive } from "../lib/live";
import { Link, navigate, setQuery, useLocation } from "../lib/router";
import { SearchBox } from "./Movies";

const FROM: Record<string, string> = { manual: "by you", automation: "automatically", webhook: "on import", api: "through the API" };

function useRequestActions(after: () => void) {
  const { toast, ask } = useUi();
  const { busy, run } = useAction();
  const post = (r: Req, action: string, msg?: string) =>
    run(`${action}${r.id}`, async () => {
      await api.post(`/requests/${r.id}/${action}`);
      if (msg) toast(msg);
      after();
    });
  return {
    busy,
    cancel: (r: Req) => post(r, "cancel"),
    resume: (r: Req) => post(r, "resume", "Continuing where it stopped"),
    flagged: (r: Req) => post(r, "retranslate-flagged", "Translating the flagged lines again"),
    retry: async (r: Req) => {
      const ok = await ask({
        title: "Start this translation over?",
        body: "All lines, including your edits, are discarded. The subtitle file is replaced when the new translation finishes.",
        confirm: "Start over", danger: true,
      });
      if (ok) await post(r, "retry");
    },
    remove: async (r: Req) => {
      const ok = await ask({
        title: "Remove this translation from the list?",
        body: "Its saved lines are deleted and can't be edited here afterwards. The subtitle file stays where it is.",
        confirm: "Remove", danger: true,
      });
      if (ok) await run(`delete${r.id}`, async () => { await api.del(`/requests/${r.id}`); after(); });
    },
  };
}

export function Translations() {
  const { query } = useLocation();
  const { name } = useLangs();
  const status = query.get("status") ?? "", page = Number(query.get("page") ?? 1), q = query.get("q") ?? "";
  const params = new URLSearchParams({ ...(status && { status }), q, page: String(page), size: "50" });
  const { data, error, reload, setData } = useApi<Page<Req> & { counts: Partial<Record<ReqStatus, number>> }>(`/requests?${params}`);
  const soon = useDebounced(reload, 600);
  useLive({
    "request.progress": (r) => {
      const known = data?.items.find((x) => x.id === r.id);
      if (!known || known.status !== r.status) soon();
      setData((d) => d && { ...d, items: d.items.map((x) => (x.id === r.id ? { ...x, ...r } : x)) });
    },
    "request.created": soon, "request.deleted": soon, reconnected: soon,
  });
  const act = useRequestActions(reload);
  const { ask } = useUi();
  const { run } = useAction();
  const c = data?.counts ?? {};
  const active = (c.pending ?? 0) + (c.in_progress ?? 0);
  const done = (c.completed ?? 0) + (c.cancelled ?? 0) + (c.failed ?? 0);
  const clear = async () => {
    const ok = await ask({
      title: "Clear finished translations?",
      body: "Removes completed, failed and cancelled entries from this list. Subtitle files are kept, and entries that need review stay.",
      confirm: "Clear", danger: true,
    });
    if (ok) await run("clear", async () => { await api.post("/requests/clear", { statuses: ["completed", "failed", "cancelled"] }); await reload(); });
  };
  const detail = (r: Req) =>
    r.status === "needs_review" ? `${plural(r.flagged_lines, "line")} flagged`
      : isActive(r.status) ? (r.total_lines ? `${r.done_lines} of ${r.total_lines} lines` : "")
        : `${ago(r.completed_at)}${r.cost_usd ? `, ${money(r.cost_usd)}` : ""}`;
  return (
    <>
      <PageHead title="Translations" sub={data && (active ? `${plural(active, "translation")} in the queue` : "Nothing in the queue")}>
        {done > 0 && <Button onClick={clear}>Clear finished</Button>}
      </PageHead>
      <div className="mb-3"><SearchBox placeholder="Search translations" /></div>
      <div className="mb-4">
        <Chips label="Filter by status" value={status} onChange={(v) => setQuery({ status: v })} options={[
          { value: "", label: "All" }, { value: "active", label: "Active", count: active }, { value: "needs_review", label: "Needs review", count: c.needs_review },
          { value: "completed", label: "Completed", count: c.completed }, { value: "failed", label: "Failed", count: c.failed }, { value: "cancelled", label: "Cancelled", count: c.cancelled },
        ]} />
      </div>
      {error ? <Problem message={error} retry={reload} /> : !data ? <Loading /> : !data.items.length ? (
        status || q
          ? <Empty title="Nothing matches" action={<Button onClick={() => setQuery({ status: null, q: null })}>Clear filters</Button>} />
          : <Empty title="No translations yet" action={<LinkButton href="/movies?filter=missing" variant="primary">See movies missing subtitles</LinkButton>}>
              Pick a movie or episode and choose Translate. Progress shows up here line by line.
            </Empty>
      ) : (
        <ul className="overflow-hidden rounded-2xl bg-s1">
          {data.items.map((r) => (
            <li key={r.id} className="relative flex min-h-18 flex-wrap items-center gap-x-4 gap-y-1 px-4 py-2 hover:bg-s2/60 sm:flex-nowrap">
              {r.status === "in_progress" && <span className="absolute bottom-0 left-0 h-0.5 bg-accent transition-[width]" style={{ width: `${r.progress}%` }} />}
              <div className="min-w-0 flex-1 basis-full sm:basis-0">
                <Link href={`/translations/${r.id}`} className="block py-0.5 font-medium break-words hover:text-accent">{r.title}</Link>
                <span className="text-sm text-mute">{r.source_lang ? name(r.source_lang) : "Detecting"} to {name(r.target_lang)}, started {FROM[r.trigger] ?? r.trigger}</span>
                {r.error && <span className="block text-sm break-words text-bad">{r.error}</span>}
              </div>
              <div className="flex-1 text-sm sm:w-44 sm:flex-none">
                <StatusText status={r.status} progress={r.progress} />
                <span className="num block text-mute">{detail(r)}</span>
              </div>
              <div className="flex">
                {isActive(r.status) && <Button variant="ghost" icon="stop" aria-label={`Cancel ${r.title}`} title="Cancel" busy={act.busy === `cancel${r.id}`} onClick={() => act.cancel(r)} />}
                {(r.status === "failed" || r.status === "cancelled") && <Button variant="ghost" icon="play" aria-label={`Resume ${r.title}`} title="Resume" busy={act.busy === `resume${r.id}`} onClick={() => act.resume(r)} />}
                {!isActive(r.status) && <Button variant="ghost" icon="trash" aria-label={`Remove ${r.title} from the list`} title="Remove from list" onClick={() => act.remove(r)} />}
              </div>
            </li>
          ))}
        </ul>
      )}
      {data && <Pager page={page} size={50} total={data.total} onPage={(p) => setQuery({ page: String(p) })} />}
    </>
  );
}

/** Subtitle markup for reading: italics etc. are shown, never interpreted as HTML. */
function Cue({ text }: { text: string }) {
  const on = { i: false, b: false, u: false };
  const out: ReactNode[] = [];
  text.split(/(<\/?[ibu]>)/i).forEach((p, n) => {
    const m = /^<(\/?)([ibu])>$/i.exec(p);
    if (m) on[m[2].toLowerCase() as "i" | "b" | "u"] = !m[1];
    else if (p) out.push(<span key={n} className={`${on.i ? "italic" : ""} ${on.b ? "font-bold" : ""} ${on.u ? "underline" : ""}`}>{p}</span>);
  });
  return <>{out}</>;
}

interface RowProps { line: Line; rtl: boolean; lang: string; editable: boolean; showService: boolean; onSave: (l: Line, t: string) => Promise<boolean> }
function LineRow({ line, rtl, lang, editable, showService, onSave }: RowProps) {
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { name } = useLangs();
  const flagged = line.status === "flagged";
  const dir = rtl ? "rtl" : "ltr";
  const save = async () => {
    if (draft === null || !draft.trim()) return;
    if (draft === (line.target ?? "") && !flagged) return setDraft(null);
    setBusy(true);
    const ok = await onSave(line, draft);
    setBusy(false);
    if (ok) setDraft(null);
  };
  const note = flagged ? `Flagged: ${reason(line.flag_reason) || "check this line"}`
    : line.status === "edited" ? "Edited by you"
      : showService && line.service_name ? (line.service_name === "cache" ? "Reused from an earlier translation" : line.service_name) : null;
  return (
    <li className={`line-row relative grid gap-x-5 gap-y-1 px-4 py-3 md:grid-cols-[72px_1fr_1fr_48px] ${flagged ? "bg-warn/10" : ""}`}>
      <span className="num pt-0.5 text-sm text-mute" title={`Line ${line.position}`}>{clock(line.start_ms)}</span>
      <div className="min-w-0">
        <div className="whitespace-pre-line break-words text-mute" dir="auto"><Cue text={line.source} /></div>
        {line.is_secondary && <span className="mt-0.5 block text-sm">Spoken in {name(line.detected_lang)}</span>}
      </div>
      <div className="min-w-0">
        {draft !== null ? (
          <div className="grid gap-2">
            <textarea autoFocus dir={dir} lang={lang} aria-label={`Translation of line ${line.position}`} className="field" rows={Math.max(2, draft.split("\n").length)} value={draft} onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Escape") setDraft(null); if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) void save(); }} />
            <div className="flex gap-2">
              <Button variant="primary" busy={busy} disabled={!draft.trim()} onClick={save}>Save line</Button>
              <Button onClick={() => setDraft(null)}>Cancel</Button>
            </div>
          </div>
        ) : line.target
          ? <div dir={dir} lang={lang} className="whitespace-pre-line break-words"><Cue text={line.target} /></div>
          : <span className="text-mute">{line.status === "pending" ? "Waiting" : "No translation"}</span>}
        {draft === null && note && <span className={`mt-1 flex items-center gap-1.5 text-sm ${flagged ? "text-warn" : "text-mute"}`}>{flagged && <Icon name="warn" size={14} />}{note}</span>}
      </div>
      <div className="absolute top-0 right-1 md:static md:-my-2">
        {editable && draft === null && <Button variant="ghost" icon="edit" aria-label={`Edit line ${line.position}`} onClick={() => setDraft(line.target ?? "")} />}
      </div>
    </li>
  );
}

export function RequestDetail({ id }: { id: number }) {
  const { query } = useLocation();
  const { name } = useLangs();
  const { data: r, error, reload, setData } = useApi<ReqDetail>(`/requests/${id}`);
  const soon = useDebounced(reload, 300);
  const act = useRequestActions(reload);
  const { toast } = useUi();
  useLive({
    "request.line": (l) => {
      if (l.request_id !== id) return;
      if (r && !r.lines.length) soon(); // lines were created after this page loaded
      setData((d) => d && { ...d, lines: d.lines.map((x) => (x.position === l.position ? { ...x, target: l.target, status: l.status, service_name: l.service_name, flag_reason: l.flag_reason } : x)) });
    },
    "request.progress": (p) => {
      if (p.id !== id) return;
      if (r && (r.status !== p.status || (p.total_lines && !r.lines.length))) soon();
      setData((d) => d && { ...d, ...p });
    },
    "request.deleted": (d) => { if (d.id === id) navigate("/translations"); },
    reconnected: soon,
  });
  const flagged = useMemo(() => r?.lines.filter((l) => l.status === "flagged") ?? [], [r]);
  const show = query.get("show") ?? "all";
  const back = { href: "/translations", label: "Translations" };
  if (error) return <><PageHead title="Translation" back={back} /><Problem message={error} retry={reload} /></>;
  if (!r) return <Loading />;

  const services = new Set(r.lines.map((l) => l.service_name).filter((s) => s && s !== "manual"));
  const lines = show === "flagged" ? flagged : r.lines;
  const active = isActive(r.status);
  const save = async (l: Line, target: string) => {
    try {
      const res = await api.patch<{ line: Line; request: Req }>(`/requests/${id}/lines/${l.id}`, { target });
      setData((d) => d && { ...d, ...res.request, lines: d.lines.map((x) => (x.id === l.id ? { ...x, ...res.line } : x)) });
      return true;
    } catch (e) {
      toast(errText(e), { tone: "bad" });
      return false;
    }
  };
  return (
    <>
      <PageHead title={r.title} back={back} sub={`${r.source_lang ? name(r.source_lang) : "Detecting"} to ${name(r.target_lang)}${r.secondary_langs.length ? `, with some ${r.secondary_langs.map(name).join(" and ")}` : ""}`}>
        {active && <Button icon="stop" busy={act.busy === `cancel${id}`} onClick={() => act.cancel(r)}>Cancel</Button>}
        {(r.status === "failed" || r.status === "cancelled") && <Button variant="primary" icon="play" busy={act.busy === `resume${id}`} onClick={() => act.resume(r)}>Resume</Button>}
        {r.status === "needs_review" && flagged.length > 0 && <Button variant="primary" busy={act.busy === `retranslate-flagged${id}`} onClick={() => act.flagged(r)}>Translate flagged lines again</Button>}
        {r.output_exists && !active && <a href={`/api/requests/${id}/download`} download className="inline-flex min-h-12 items-center gap-2 rounded-xl bg-s2 px-4 hover:bg-s3"><Icon name="download" />Download</a>}
        {!active && <Button icon="refresh" onClick={() => act.retry(r)}>Start over</Button>}
        {r.movie_id && <LinkButton href={`/movies/${r.movie_id}`}>Open movie</LinkButton>}
      </PageHead>
      <section className="mb-4 rounded-2xl bg-s1 p-5">
        <div className="flex flex-wrap items-center gap-x-6 gap-y-1">
          <StatusText status={r.status} progress={r.progress} />
          {r.total_lines > 0 && <span className="num text-mute">{r.done_lines} of {plural(r.total_lines, "line")}</span>}
          {r.cost_usd > 0 && <span className="num text-mute">{money(r.cost_usd)}</span>}
          {!active && <span className="text-mute">{ago(r.completed_at)}</span>}
        </div>
        {active && (
          <div role="progressbar" aria-label="Translation progress" aria-valuenow={r.progress} aria-valuemin={0} aria-valuemax={100} className="mt-3 h-1.5 overflow-hidden rounded-full bg-s3">
            <div className="h-full rounded-full bg-accent transition-[width] duration-500" style={{ width: `${r.progress}%` }} />
          </div>
        )}
        {r.error && <p role="alert" className="mt-3 break-words text-bad">{r.error}</p>}
        <p className="mt-3 text-sm wrap-anywhere text-mute">{r.output_exists ? "Saved as" : "Will be saved as"} {r.output_path}</p>
      </section>
      {r.lines.length > 0 && (
        <>
          {(flagged.length > 0 || show === "flagged") && (
            <div className="mb-3">
              <Chips label="Show lines" value={show} onChange={(v) => setQuery({ show: v === "all" ? null : v })} options={[{ value: "all", label: "All lines", count: r.lines.length }, { value: "flagged", label: "Flagged", count: flagged.length }]} />
            </div>
          )}
          {lines.length
            ? <ol className="overflow-hidden rounded-2xl bg-s1 py-1">{lines.map((l) => <LineRow key={l.id} line={l} rtl={r.rtl} lang={r.target_lang} editable={!active} showService={services.size > 1} onSave={save} />)}</ol>
            : <Empty title="No flagged lines left" action={<Button onClick={() => setQuery({ show: null })}>Show all lines</Button>} />}
        </>
      )}
    </>
  );
}
